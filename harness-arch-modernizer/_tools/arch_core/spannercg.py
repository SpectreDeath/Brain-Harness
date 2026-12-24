"""Pure-stdlib AST indexed code graph (`spannercg` concept) with CDC-lite incremental re-indexing.

Parses Python source strictly as static data using ``ast.parse`` — zero code execution,
zero third-party dependencies, zero network access. Tracks symbols, imports, and call edges
from a declared root, reuses unchanged files via content-hash CDC-lite state, and enforces
coverage honesty (unparsed files are reported as ``unknown`` and ``absence_claimable`` is
strictly ``False`` for static AST queries).
"""

from __future__ import annotations

import ast
from dataclasses import dataclass
import hmac
import json
import os
from pathlib import Path
import stat
from typing import Any

from .envelope import (
    CoverageDeclaration,
    make_envelope,
    make_facet,
    make_signature,
    sha256_hex,
)
from .io_guard import TargetFailure, sanitize_path, utc_now_iso

SPANNERCG_SCHEMA = "arch_core.spannercg/1"
SPANNERCG_STATE_SCHEMA = "arch_core.spannercg_state/1"
SPANNERCG_QUERY_SCHEMA = "arch_core.spannercg_query/1"

_IGNORE_DIRS = frozenset(
    {
        ".git",
        ".venv",
        "node_modules",
        "__pycache__",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
    }
)
_STATIC_ABSENCE_REASON = "static_ast_cannot_rule_out_dynamic_dispatch"
_DYNAMIC_CALL_NAMES = frozenset({"getattr", "eval", "exec", "__import__", "import_module"})


def _is_pos_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val > 0


@dataclass(frozen=True, slots=True)
class SpannercgBudgets:
    """Strict positive integer bounds for indexing a declared Python root."""

    max_files: int = 500
    max_bytes: int = 512 * 1024
    max_total_bytes: int = 16 * 1024 * 1024
    max_nodes: int = 10_000
    max_edges: int = 50_000
    max_warnings: int = 100

    def __post_init__(self) -> None:
        for field_name in (
            "max_files",
            "max_bytes",
            "max_total_bytes",
            "max_nodes",
            "max_edges",
            "max_warnings",
        ):
            val = getattr(self, field_name)
            if not _is_pos_int(val):
                raise TargetFailure(
                    "selection",
                    f"Budget {field_name} must be a positive integer (got {val!r})",
                    operation="spannercg_budgets",
                )


def _normalize_py_bytes(raw: bytes) -> bytes:
    return raw.replace(b"\r\n", b"\n")


def _module_name_for_rel(rel_posix: str) -> str:
    p = Path(rel_posix)
    parts = list(p.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts) if parts else "__root__"


def _package_parts_for_rel(rel_posix: str) -> list[str]:
    p = Path(rel_posix)
    parts = list(p.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        return parts[:-1]
    return parts[:-1]


def _resolve_relative_module(pkg_parts: list[str], module: str | None, level: int) -> str:
    # level=1 means current package; level=2 means parent package.
    up = level - 1
    if up > len(pkg_parts):
        base: list[str] = []
    else:
        base = pkg_parts[: len(pkg_parts) - up] if up > 0 else list(pkg_parts)
    if module:
        return ".".join([*base, *module.split(".")]) if base else module
    return ".".join(base)


def _static_name_of(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _static_name_of(node.value)
        if prefix is not None:
            return f"{prefix}.{node.attr}"
        return None
    if isinstance(node, ast.Call):
        return _static_name_of(node.func)
    return None


def _extract_decorator_names(decorators: list[ast.expr]) -> list[str]:
    names: list[str] = []
    for dec in decorators:
        nm = _static_name_of(dec)
        if nm:
            names.append(nm)
    return names


def _extract_arg_names(args: ast.arguments) -> list[str]:
    out: list[str] = []
    for arg in list(args.posonlyargs) + list(args.args) + list(args.kwonlyargs):
        out.append(arg.arg)
    if args.vararg is not None:
        out.append(f"*{args.vararg.arg}")
    if args.kwarg is not None:
        out.append(f"**{args.kwarg.arg}")
    return out


class _ModuleAstExtractor(ast.NodeVisitor):
    """Pure static AST visitor extracting symbols, imports, and call edges."""

    def __init__(self, *, module_name: str, rel_path: str, is_package_init: bool) -> None:
        self.module_name = module_name
        self.rel_path = rel_path
        self.pkg_parts = (
            module_name.split(".")
            if is_package_init and module_name != "__root__"
            else _package_parts_for_rel(rel_path)
        )
        self.symbols: list[dict[str, Any]] = []
        self.imports: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []
        self.dynamic_call_count = 0
        self.dynamic_import_count = 0

        self._scope_stack: list[tuple[str, str]] = [("module", module_name)]
        self._local_symbols: dict[str, str] = {}
        self._import_aliases: dict[str, str] = {}
        self._module_aliases: dict[str, str] = {}

    def _current_scope_qname(self) -> str:
        return self._scope_stack[-1][1]

    def _current_class_qname(self) -> str | None:
        for kind, qname in reversed(self._scope_stack):
            if kind == "class":
                return qname
        return None

    def _qualify(self, name: str) -> str:
        cur = self._current_scope_qname()
        return f"{cur}.{name}" if cur else name

    def _record_import(
        self,
        *,
        target: str,
        imported_module: str,
        imported_name: str | None,
        alias: str | None,
        level: int,
        lineno: int,
        is_wildcard: bool = False,
    ) -> None:
        entry: dict[str, Any] = {
            "from_module": self.module_name,
            "to_target": target,
            "module": imported_module,
            "name": imported_name,
            "alias": alias,
            "level": level,
            "is_wildcard": is_wildcard,
            "file": self.rel_path,
            "lineno": lineno,
        }
        self.imports.append(entry)
        if is_wildcard:
            self.dynamic_import_count += 1
            return
        local_name = alias or (imported_name if imported_name else imported_module.split(".")[0])
        if imported_name is None:
            bind_target = imported_module if alias else imported_module.split(".")[0]
            self._module_aliases[local_name] = bind_target
        else:
            self._import_aliases[local_name] = target

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            self._record_import(
                target=alias.name,
                imported_module=alias.name,
                imported_name=None,
                alias=alias.asname,
                level=0,
                lineno=node.lineno,
            )

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        base_mod = (
            _resolve_relative_module(self.pkg_parts, node.module, node.level)
            if node.level > 0
            else (node.module or "")
        )
        for alias in node.names:
            if alias.name == "*":
                self._record_import(
                    target=f"{base_mod}.*" if base_mod else "*",
                    imported_module=base_mod,
                    imported_name="*",
                    alias=None,
                    level=node.level,
                    lineno=node.lineno,
                    is_wildcard=True,
                )
            else:
                target = f"{base_mod}.{alias.name}" if base_mod else alias.name
                self._record_import(
                    target=target,
                    imported_module=base_mod,
                    imported_name=alias.name,
                    alias=alias.asname,
                    level=node.level,
                    lineno=node.lineno,
                )

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        qname = self._qualify(node.name)
        end_line = getattr(node, "end_lineno", node.lineno) or node.lineno
        self._local_symbols[node.name] = qname
        self.symbols.append(
            {
                "qname": qname,
                "name": node.name,
                "kind": "class",
                "module": self.module_name,
                "file": self.rel_path,
                "lineno": node.lineno,
                "end_lineno": end_line,
                "is_public": not node.name.startswith("_"),
                "decorators": _extract_decorator_names(node.decorator_list),
                "bases": [b for b in (_static_name_of(x) for x in node.bases) if b],
            }
        )
        self._scope_stack.append(("class", qname))
        self.generic_visit(node)
        self._scope_stack.pop()

    def _visit_func(self, node: ast.FunctionDef | ast.AsyncFunctionDef, *, is_async: bool) -> None:
        qname = self._qualify(node.name)
        end_line = getattr(node, "end_lineno", node.lineno) or node.lineno
        in_class = self._scope_stack[-1][0] == "class"
        if in_class:
            kind = "async_method" if is_async else "method"
        else:
            kind = "async_function" if is_async else "function"
        if len(self._scope_stack) == 1:
            self._local_symbols[node.name] = qname
        self.symbols.append(
            {
                "qname": qname,
                "name": node.name,
                "kind": kind,
                "module": self.module_name,
                "file": self.rel_path,
                "lineno": node.lineno,
                "end_lineno": end_line,
                "is_public": not node.name.startswith("_"),
                "params": _extract_arg_names(node.args),
                "decorators": _extract_decorator_names(node.decorator_list),
            }
        )
        self._scope_stack.append(("function", qname))
        self.generic_visit(node)
        self._scope_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._visit_func(node, is_async=False)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._visit_func(node, is_async=True)

    def visit_Assign(self, node: ast.Assign) -> None:
        if len(self._scope_stack) == 1:
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id.isupper():
                    qname = self._qualify(target.id)
                    self._local_symbols[target.id] = qname
                    self.symbols.append(
                        {
                            "qname": qname,
                            "name": target.id,
                            "kind": "constant",
                            "module": self.module_name,
                            "file": self.rel_path,
                            "lineno": node.lineno,
                            "end_lineno": getattr(node, "end_lineno", node.lineno) or node.lineno,
                            "is_public": not target.id.startswith("_"),
                        }
                    )
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if len(self._scope_stack) == 1 and isinstance(node.target, ast.Name) and node.target.id.isupper():
            qname = self._qualify(node.target.id)
            self._local_symbols[node.target.id] = qname
            self.symbols.append(
                {
                    "qname": qname,
                    "name": node.target.id,
                    "kind": "constant",
                    "module": self.module_name,
                    "file": self.rel_path,
                    "lineno": node.lineno,
                    "end_lineno": getattr(node, "end_lineno", node.lineno) or node.lineno,
                    "is_public": not node.target.id.startswith("_"),
                }
            )
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        caller = self._current_scope_qname()
        func = node.func
        raw_callee: str | None = None
        callee: str
        resolution: str

        if isinstance(func, ast.Name):
            raw_callee = func.id
            if raw_callee in _DYNAMIC_CALL_NAMES:
                self.dynamic_call_count += 1
                if raw_callee in ("__import__", "import_module"):
                    self.dynamic_import_count += 1
                callee = raw_callee
                resolution = "dynamic_unknown"
            elif raw_callee in self._local_symbols:
                callee = self._local_symbols[raw_callee]
                resolution = "local"
            elif raw_callee in self._import_aliases:
                callee = self._import_aliases[raw_callee]
                resolution = "imported"
            else:
                callee = raw_callee
                resolution = "unresolved"
        elif isinstance(func, ast.Attribute):
            raw_callee = _static_name_of(func)
            if raw_callee is None:
                callee = f"<dynamic>.{func.attr}"
                raw_callee = callee
                resolution = "dynamic_unknown"
                self.dynamic_call_count += 1
            else:
                parts = raw_callee.split(".")
                head = parts[0]
                tail = ".".join(parts[1:])
                if head in ("self", "cls"):
                    cls_qname = self._current_class_qname()
                    if cls_qname is not None:
                        callee = f"{cls_qname}.{tail}"
                        resolution = "self_method"
                    else:
                        callee = raw_callee
                        resolution = "attribute_unresolved"
                elif head in self._module_aliases:
                    callee = f"{self._module_aliases[head]}.{tail}"
                    resolution = "imported"
                elif head in self._import_aliases:
                    callee = f"{self._import_aliases[head]}.{tail}"
                    resolution = "imported"
                else:
                    callee = raw_callee
                    resolution = "attribute_unresolved"
        else:
            callee = "<dynamic_expr>"
            raw_callee = callee
            resolution = "dynamic_unknown"
            self.dynamic_call_count += 1

        self.calls.append(
            {
                "caller": caller,
                "callee": callee,
                "raw_callee": raw_callee,
                "file": self.rel_path,
                "lineno": node.lineno,
                "resolution": resolution,
            }
        )
        self.generic_visit(node)


def _check_contained_real_path(candidate: Path, real_root: Path, *, rel_label: str) -> Path:
    resolved = Path(os.path.realpath(str(candidate)))
    if not resolved.is_relative_to(real_root):
        raise TargetFailure(
            "access",
            f"path_escape:{rel_label}: symlink or path points outside declared root",
            operation="spannercg_index",
            path=rel_label,
        )
    return resolved


def _is_binary_bytes(raw: bytes) -> bool:
    return b"\x00" in raw


def _parse_python_entry(
    *,
    path: Path,
    rel_posix: str,
    file_sha: str,
    size_bytes: int,
    raw_bytes: bytes,
) -> dict[str, Any]:
    module_name = _module_name_for_rel(rel_posix)
    if _is_binary_bytes(raw_bytes):
        return _seal_record({
            "status": "unparsed",
            "reason": "binary_file",
            "path": rel_posix,
            "module": module_name,
            "sha256": file_sha,
            "size_bytes": size_bytes,
            "error": "File contains NUL bytes and cannot be parsed as Python source",
        })
    try:
        source_text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        return _seal_record({
            "status": "unparsed",
            "reason": "decode_error",
            "path": rel_posix,
            "module": module_name,
            "sha256": file_sha,
            "size_bytes": size_bytes,
            "error": f"Invalid UTF-8 at byte {exc.start}: {exc.reason}",
        })
    try:
        tree = ast.parse(source_text, filename=rel_posix)
    except SyntaxError as exc:
        return _seal_record({
            "status": "unparsed",
            "reason": "syntax_error",
            "path": rel_posix,
            "module": module_name,
            "sha256": file_sha,
            "size_bytes": size_bytes,
            "error": f"SyntaxError at line {exc.lineno}: {exc.msg}",
        })
    except (ValueError, RecursionError) as exc:
        return _seal_record({
            "status": "unparsed",
            "reason": "ast_error",
            "path": rel_posix,
            "module": module_name,
            "sha256": file_sha,
            "size_bytes": size_bytes,
            "error": f"{type(exc).__name__}: {exc}",
        })

    is_pkg_init = Path(rel_posix).name == "__init__.py"
    visitor = _ModuleAstExtractor(
        module_name=module_name,
        rel_path=rel_posix,
        is_package_init=is_pkg_init,
    )
    visitor.visit(tree)

    return _seal_record({
        "status": "parsed",
        "reason": None,
        "path": rel_posix,
        "module": module_name,
        "sha256": file_sha,
        "size_bytes": size_bytes,
        "symbols": visitor.symbols,
        "imports": visitor.imports,
        "calls": visitor.calls,
        "dynamic_call_count": visitor.dynamic_call_count,
        "dynamic_import_count": visitor.dynamic_import_count,
    })


def _compute_record_seal(entry: dict[str, Any]) -> str:
    body = {k: v for k, v in entry.items() if k != "record_seal"}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return sha256_hex(canonical)


def _seal_record(entry: dict[str, Any]) -> dict[str, Any]:
    return {**entry, "record_seal": _compute_record_seal(entry)}


def _is_nonneg_int(val: Any) -> bool:
    return isinstance(val, int) and not isinstance(val, bool) and val >= 0


def _verify_record_seal(entry: dict[str, Any], rel_posix: str) -> bool:
    seal = entry.get("record_seal")
    if not isinstance(seal, str) or not seal:
        return False
    if entry.get("path") != rel_posix:
        return False
    if entry.get("module") != _module_name_for_rel(rel_posix):
        return False
    if entry.get("status") == "parsed":
        for list_key in ("symbols", "imports", "calls"):
            items = entry.get(list_key)
            if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
                return False
        if not _is_nonneg_int(entry.get("dynamic_call_count")) or not _is_nonneg_int(entry.get("dynamic_import_count")):
            return False
    return hmac.compare_digest(seal, _compute_record_seal(entry))


def _validate_state_dict(
    state: Any,
    source_label: str = "<state>",
    *,
    verify_seals: bool = True,
) -> dict[str, Any]:
    if not isinstance(state, dict):
        raise TargetFailure("malformed", "State payload must be a JSON object", operation="spannercg_load_state", path=source_label)
    if state.get("schema") != SPANNERCG_STATE_SCHEMA:
        raise TargetFailure(
            "malformed",
            f"Unsupported state schema {state.get('schema')!r}; expected {SPANNERCG_STATE_SCHEMA!r}",
            operation="spannercg_load_state",
            path=source_label,
        )
    files = state.get("files")
    if not isinstance(files, dict):
        raise TargetFailure("malformed", "State 'files' must be a JSON object", operation="spannercg_load_state", path=source_label)
    for rel, entry in files.items():
        if not isinstance(rel, str) or not rel or not isinstance(entry, dict):
            raise TargetFailure("malformed", f"Malformed state entry for {rel!r}", operation="spannercg_load_state", path=source_label)
        if not isinstance(entry.get("sha256"), str) or entry.get("status") not in ("parsed", "unparsed"):
            raise TargetFailure("malformed", f"Invalid sha256/status in state entry for {rel!r}", operation="spannercg_load_state", path=source_label)
        if verify_seals and not _verify_record_seal(entry, rel):
            raise TargetFailure(
                "integrity",
                f"CDC record seal missing or invalid for {rel!r}",
                operation="spannercg_load_state",
                path=source_label,
                integrity_check="record_seal",
            )
    return state


def load_code_graph_state(
    state_path: str | Path,
    *,
    max_bytes: int = 32 * 1024 * 1024,
    verify_seals: bool = True,
) -> dict[str, Any]:
    """Load and validate a persisted CDC-lite code-graph state file."""
    p = Path(state_path)
    if not p.is_file():
        raise TargetFailure("access", f"State file not found: {sanitize_path(p)}", operation="spannercg_load_state", path=p)
    size = p.stat().st_size
    if size > max_bytes:
        raise TargetFailure("truncated", f"State file size {size} exceeds {max_bytes}", operation="spannercg_load_state", path=p)
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TargetFailure("malformed", f"Invalid state JSON in {sanitize_path(p)}: {exc}", operation="spannercg_load_state", path=p) from exc
    return _validate_state_dict(doc, str(p), verify_seals=verify_seals)


def _atomic_write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(path.suffix + ".tmp")
    tmp_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp_path, path)


def _discover_python_files(
    root_dir: Path,
    real_root: Path,
    budgets: SpannercgBudgets,
) -> tuple[list[tuple[str, Path, os.stat_result]], int, list[dict[str, Any]], int]:
    """Walk declared root without following symlinks; count skipped .py files and fail closed on symlink escapes."""
    entries: list[tuple[str, Path, os.stat_result]] = []
    skipped_entries: list[dict[str, Any]] = []
    skipped_total = 0

    def _record_skip(entry: dict[str, Any]) -> None:
        nonlocal skipped_total
        skipped_total += 1
        if len(skipped_entries) < budgets.max_files:
            skipped_entries.append(entry)

    def _count_ignored_dir_py(ignored_dir: Path, dir_label: str) -> None:
        for icur, isubdirs, ifiles in os.walk(ignored_dir, followlinks=False):
            icur_path = Path(icur)
            # Never recurse through symlinked subdirectories inside ignored dirs.
            isubdirs[:] = [d for d in sorted(isubdirs) if not os.path.islink(icur_path / d)]
            for ifname in sorted(ifiles):
                if not ifname.endswith(".py"):
                    continue
                ifpath = icur_path / ifname
                rel_if = ifpath.relative_to(real_root).as_posix()
                _record_skip(
                    {
                        "path": rel_if,
                        "module": _module_name_for_rel(rel_if),
                        "state": "unknown",
                        "reason": "ignored_dir",
                        "size_bytes": 0,
                        "error": f"Skipped .py file inside ignored directory '{dir_label}'",
                    }
                )

    for cur_dir, dirnames, filenames in os.walk(real_root, followlinks=False):
        cur_path = Path(cur_dir)
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            dpath = cur_path / dname
            rel_d = dpath.relative_to(real_root).as_posix()
            if os.path.islink(dpath):
                _check_contained_real_path(dpath, real_root, rel_label=rel_d)
                # Never recurse through directory symlinks (avoids cycles and double-indexing).
                _record_skip(
                    {
                        "path": rel_d,
                        "module": None,
                        "state": "unknown",
                        "reason": "symlink_dir",
                        "size_bytes": 0,
                        "error": "Contained directory symlink was not traversed",
                    }
                )
                continue
            if dname in _IGNORE_DIRS:
                _count_ignored_dir_py(dpath, dname)
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            if not fname.endswith(".py"):
                continue
            fpath = cur_path / fname
            rel_f = fpath.relative_to(real_root).as_posix()
            if os.path.islink(fpath):
                _check_contained_real_path(fpath, real_root, rel_label=rel_f)
                # Even contained file symlinks are checked above; count honestly without following.
                _record_skip(
                    {
                        "path": rel_f,
                        "module": _module_name_for_rel(rel_f),
                        "state": "unknown",
                        "reason": "symlink",
                        "size_bytes": 0,
                        "error": "Contained symlinked .py file was not followed",
                    }
                )
                continue
            try:
                st = os.lstat(fpath)
            except OSError as exc:
                raise TargetFailure("io", f"Unable to stat {rel_f}: {exc}", operation="spannercg_index", path=rel_f) from exc
            if not stat.S_ISREG(st.st_mode):
                _record_skip(
                    {
                        "path": rel_f,
                        "module": _module_name_for_rel(rel_f),
                        "state": "unknown",
                        "reason": "non_regular_file",
                        "size_bytes": 0,
                        "error": "Non-regular .py entry was not read",
                    }
                )
                continue
            entries.append((rel_f, fpath, st))

    entries.sort(key=lambda item: item[0])
    skipped_entries.sort(key=lambda item: item["path"])
    omitted = max(0, len(entries) - budgets.max_files)
    return entries[: budgets.max_files], omitted, skipped_entries, skipped_total


def _compute_tree_sha256(file_records: dict[str, dict[str, Any]]) -> str:
    manifest = [
        {"path": rel, "sha256": rec["sha256"], "status": rec["status"]}
        for rel, rec in sorted(file_records.items())
    ]
    return sha256_hex(json.dumps(manifest, sort_keys=True, separators=(",", ":")))


def _annotate_internal_resolution(
    known_modules: set[str],
    imports: list[dict[str, Any]],
    calls: list[dict[str, Any]],
    known_symbols: set[str],
) -> None:
    for imp in imports:
        mod = imp.get("module") or ""
        tgt = imp.get("to_target") or ""
        imp["resolved_internal"] = bool(
            mod in known_modules
            or tgt in known_modules
            or tgt in known_symbols
            or any(m.startswith(tgt + ".") for m in known_modules if tgt)
        )
    for call in calls:
        callee = call.get("callee") or ""
        call["resolved_internal"] = callee in known_symbols


def index_code_graph(
    root_dir: str | Path,
    *,
    previous_state: dict[str, Any] | None = None,
    state_path: str | Path | None = None,
    budgets: SpannercgBudgets | None = None,
    root_label: str | None = None,
) -> dict[str, Any]:
    """Index Python symbols, imports, and call edges from a declared root with CDC-lite re-indexing.

    Data is parsed strictly via ``ast.parse`` and never executed.
    """
    b = budgets or SpannercgBudgets()
    raw_root = Path(root_dir)
    if not raw_root.exists():
        raise TargetFailure("access", f"Declared root does not exist: {sanitize_path(raw_root)}", operation="spannercg_index", path=raw_root)
    real_root = Path(os.path.realpath(str(raw_root)))
    if not real_root.is_dir():
        raise TargetFailure("selection", f"Declared root must be a directory: {sanitize_path(raw_root)}", operation="spannercg_index", path=raw_root)

    prev_doc: dict[str, Any] | None = None
    if previous_state is not None:
        prev_doc = _validate_state_dict(previous_state, "<previous_state>", verify_seals=False)
    elif state_path is not None and Path(state_path).is_file():
        prev_doc = load_code_graph_state(state_path, verify_seals=False)

    prev_files: dict[str, dict[str, Any]] = prev_doc["files"] if prev_doc is not None else {}
    prev_tree_sha = prev_doc.get("tree_sha256") if prev_doc is not None else None

    discovered, omitted_files, skipped_entries, skipped_total = _discover_python_files(raw_root, real_root, b)

    file_records: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    for sk in skipped_entries:
        if len(warnings) < b.max_warnings:
            warnings.append(f"skipped:{sk['reason']}:{sk['path']}")
    added_files: list[str] = []
    modified_files: list[str] = []
    reused_files: list[str] = []
    seal_invalidated_files: list[str] = []
    total_bytes_read = 0
    budget_truncated = omitted_files > 0

    for rel_posix, fpath, st in discovered:
        prev_entry = prev_files.get(rel_posix)
        if st.st_size > b.max_bytes:
            rec = _seal_record({
                "status": "unparsed",
                "reason": "oversized",
                "path": rel_posix,
                "module": _module_name_for_rel(rel_posix),
                "sha256": f"oversized:{st.st_size}",
                "size_bytes": st.st_size,
                "error": f"File size {st.st_size} exceeds max_bytes {b.max_bytes}",
            })
            file_records[rel_posix] = rec
            if prev_entry is None:
                added_files.append(rel_posix)
            elif prev_entry.get("sha256") != rec["sha256"] or not _verify_record_seal(prev_entry, rel_posix):
                if prev_entry.get("sha256") == rec["sha256"]:
                    seal_invalidated_files.append(rel_posix)
                    if len(warnings) < b.max_warnings:
                        warnings.append(f"cdc_seal_mismatch:{rel_posix}")
                modified_files.append(rel_posix)
            else:
                reused_files.append(rel_posix)
            if len(warnings) < b.max_warnings:
                warnings.append(f"unparsed:oversized:{rel_posix}")
            continue

        if total_bytes_read + st.st_size > b.max_total_bytes:
            budget_truncated = True
            rec = _seal_record({
                "status": "unparsed",
                "reason": "total_bytes_budget_exceeded",
                "path": rel_posix,
                "module": _module_name_for_rel(rel_posix),
                "sha256": f"skipped:{st.st_size}",
                "size_bytes": st.st_size,
                "error": f"Total bytes budget {b.max_total_bytes} exceeded before reading file",
            })
            file_records[rel_posix] = rec
            if len(warnings) < b.max_warnings:
                warnings.append(f"unparsed:total_bytes_budget_exceeded:{rel_posix}")
            continue

        # Bounded read to prevent TOCTOU growth past max_bytes.
        try:
            with open(fpath, "rb") as fh:
                raw = fh.read(b.max_bytes + 1)
        except OSError as exc:
            rec = _seal_record({
                "status": "unparsed",
                "reason": "io_error",
                "path": rel_posix,
                "module": _module_name_for_rel(rel_posix),
                "sha256": f"io_error:{st.st_size}",
                "size_bytes": st.st_size,
                "error": str(exc),
            })
            file_records[rel_posix] = rec
            if len(warnings) < b.max_warnings:
                warnings.append(f"unparsed:io_error:{rel_posix}")
            continue

        if len(raw) > b.max_bytes:
            rec = _seal_record({
                "status": "unparsed",
                "reason": "oversized",
                "path": rel_posix,
                "module": _module_name_for_rel(rel_posix),
                "sha256": f"oversized:>{b.max_bytes}",
                "size_bytes": len(raw),
                "error": f"File grew past max_bytes {b.max_bytes} during read",
            })
            file_records[rel_posix] = rec
            if len(warnings) < b.max_warnings:
                warnings.append(f"unparsed:oversized:{rel_posix}")
            continue

        total_bytes_read += len(raw)
        norm = _normalize_py_bytes(raw)
        file_sha = sha256_hex(norm)

        if (
            prev_entry is not None
            and prev_entry.get("sha256") == file_sha
            and prev_entry.get("status") == "parsed"
        ):
            if _verify_record_seal(prev_entry, rel_posix):
                file_records[rel_posix] = prev_entry
                reused_files.append(rel_posix)
                continue
            seal_invalidated_files.append(rel_posix)
            if len(warnings) < b.max_warnings:
                warnings.append(f"cdc_seal_mismatch:{rel_posix}")

        rec = _parse_python_entry(
            path=fpath,
            rel_posix=rel_posix,
            file_sha=file_sha,
            size_bytes=len(raw),
            raw_bytes=norm,
        )
        file_records[rel_posix] = rec
        if prev_entry is None:
            added_files.append(rel_posix)
        else:
            modified_files.append(rel_posix)
        if rec["status"] != "parsed" and len(warnings) < b.max_warnings:
            warnings.append(f"unparsed:{rec['reason']}:{rel_posix}")

    removed_files = sorted(set(prev_files) - set(file_records))

    # Assemble flat sorted graph tables bounded by max_nodes / max_edges.
    known_modules: set[str] = set()
    all_symbols: list[dict[str, Any]] = []
    all_imports: list[dict[str, Any]] = []
    all_calls: list[dict[str, Any]] = []
    unparsed_files: list[dict[str, Any]] = []
    parsed_count = 0
    dynamic_call_count = 0
    dynamic_import_count = 0

    for rel in sorted(file_records):
        rec = file_records[rel]
        if rec["status"] == "parsed":
            parsed_count += 1
            known_modules.add(rec["module"])
            all_symbols.extend(dict(item) for item in (rec.get("symbols") or []))
            all_imports.extend(dict(item) for item in (rec.get("imports") or []))
            all_calls.extend(dict(item) for item in (rec.get("calls") or []))
            dynamic_call_count += int(rec.get("dynamic_call_count", 0))
            dynamic_import_count += int(rec.get("dynamic_import_count", 0))
        else:
            unparsed_files.append(
                {
                    "path": rec["path"],
                    "module": rec.get("module"),
                    "state": "unknown",
                    "reason": rec.get("reason") or "unknown",
                    "size_bytes": rec.get("size_bytes", 0),
                    "error": rec.get("error"),
                }
            )

    unparsed_files.extend(skipped_entries)
    unparsed_files.sort(key=lambda u: u["path"])
    skipped_overflow = max(0, skipped_total - len(skipped_entries))
    unparsed_file_count = len(unparsed_files) + skipped_overflow

    all_symbols.sort(key=lambda s: (s["file"], s["lineno"], s["qname"]))
    all_imports.sort(key=lambda e: (e["file"], e["lineno"], e["to_target"]))
    all_calls.sort(key=lambda e: (e["file"], e["lineno"], e["caller"], e["callee"]))

    known_symbol_qnames = {s["qname"] for s in all_symbols}
    _annotate_internal_resolution(known_modules, all_imports, all_calls, known_symbol_qnames)

    nodes_truncated = len(all_symbols) > b.max_nodes
    if nodes_truncated:
        all_symbols = all_symbols[: b.max_nodes]
        budget_truncated = True
        if len(warnings) < b.max_warnings:
            warnings.append(f"truncated:max_nodes:{b.max_nodes}")

    total_edges = len(all_imports) + len(all_calls)
    edges_truncated = total_edges > b.max_edges
    if edges_truncated:
        keep_imports = min(len(all_imports), b.max_edges)
        keep_calls = max(0, b.max_edges - keep_imports)
        all_imports = all_imports[:keep_imports]
        all_calls = all_calls[:keep_calls]
        budget_truncated = True
        if len(warnings) < b.max_warnings:
            warnings.append(f"truncated:max_edges:{b.max_edges}")

    tree_sha = _compute_tree_sha256(file_records)
    cdc_summary = {
        "previous_tree_sha256": prev_tree_sha,
        "tree_sha256": tree_sha,
        "unchanged": prev_tree_sha == tree_sha and prev_tree_sha is not None,
        "added_count": len(added_files),
        "modified_count": len(modified_files),
        "removed_count": len(removed_files),
        "reused_count": len(reused_files),
        "reparsed_count": len(added_files) + len(modified_files),
        "seal_invalidated_count": len(seal_invalidated_files),
        "added_files": sorted(added_files),
        "modified_files": sorted(modified_files),
        "removed_files": removed_files,
        "reused_files": sorted(reused_files),
        "seal_invalidated_files": sorted(seal_invalidated_files),
    }

    has_unparsed = unparsed_file_count > 0
    has_skipped = skipped_total > 0
    absence_reasons: list[str] = [_STATIC_ABSENCE_REASON]
    if has_unparsed:
        absence_reasons.append("unparsed_files_present")
    if has_skipped:
        absence_reasons.append("skipped_files_present")
    if budget_truncated:
        absence_reasons.append("budget_truncated")
    if dynamic_call_count > 0:
        absence_reasons.append("dynamic_calls_present")
    if dynamic_import_count > 0:
        absence_reasons.append("dynamic_imports_present")

    if parsed_count == 0:
        if not has_unparsed and not budget_truncated:
            absence_reasons.append("empty_root_no_python_files")
        cov = CoverageDeclaration(
            scope="spannercg",
            status="unknown",
            truncated=budget_truncated,
            omitted_count=omitted_files + unparsed_file_count,
            allow_absence_claim=False,
        )
    elif has_unparsed or has_skipped or budget_truncated or dynamic_call_count > 0 or dynamic_import_count > 0:
        cov = CoverageDeclaration(
            scope="spannercg",
            status="partial",
            truncated=budget_truncated,
            omitted_count=omitted_files + unparsed_file_count,
            allow_absence_claim=False,
        )
    else:
        cov = CoverageDeclaration.complete("spannercg", allow_absence_claim=False)

    if state_path is not None:
        state_doc: dict[str, Any] = {
            "schema": SPANNERCG_STATE_SCHEMA,
            "updated_at_utc": utc_now_iso(),
            "root_label": root_label or sanitize_path(raw_root),
            "tree_sha256": tree_sha,
            "files": file_records,
        }
        _atomic_write_json(Path(state_path), state_doc)

    data: dict[str, Any] = {
        "schema": SPANNERCG_SCHEMA,
        "root_label": root_label or sanitize_path(raw_root),
        "tree_sha256": tree_sha,
        "execution_performed": False,
        "network_access": False,
        "module_count": len(known_modules),
        "parsed_file_count": parsed_count,
        "unparsed_file_count": unparsed_file_count,
        "skipped_file_count": skipped_total,
        "omitted_file_count": omitted_files,
        "symbol_count": len(all_symbols),
        "import_edge_count": len(all_imports),
        "call_edge_count": len(all_calls),
        "dynamic_call_count": dynamic_call_count,
        "dynamic_import_count": dynamic_import_count,
        "bytes_read": total_bytes_read,
        "truncated": budget_truncated,
        "absence_claimable": False,
        "absence_reasons": absence_reasons,
        "cdc": cdc_summary,
        "modules": sorted(known_modules),
        "symbols": all_symbols,
        "imports": all_imports,
        "calls": all_calls,
        "unparsed_files": unparsed_files,
        "warnings": warnings,
    }

    facets = {
        "spannercg": make_facet(
            "spannercg",
            data,
            coverage=cov,
            item_count=parsed_count,
        )
    }
    sig_name = cov.status
    return make_envelope(
        target_path=root_label or str(raw_root),
        detected_kind="spannercg_index",
        facets=facets,
        signatures=[
            make_signature(
                "spannercg",
                sig_name,
                {
                    "parsed_files": parsed_count,
                    "unparsed_files": len(unparsed_files),
                    "symbols": len(all_symbols),
                    "imports": len(all_imports),
                    "calls": len(all_calls),
                    "reused": len(reused_files),
                },
            )
        ],
        limitations=absence_reasons,
        source_mode="static_analysis",
        sha256=tree_sha,
        size_bytes=total_bytes_read,
    )


def _extract_graph_data(index_or_env: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    if index_or_env.get("schema") == SPANNERCG_SCHEMA:
        if index_or_env.get("parsed_file_count", 0) == 0:
            raw_status = "unknown"
        elif (
            index_or_env.get("unparsed_file_count", 0) > 0
            or index_or_env.get("skipped_file_count", 0) > 0
            or index_or_env.get("omitted_file_count", 0) > 0
            or index_or_env.get("truncated")
        ):
            raw_status = "partial"
        else:
            raw_status = "complete"
        return index_or_env, {"status": raw_status}
    facets = index_or_env.get("facets")
    if isinstance(facets, dict) and isinstance(facets.get("spannercg"), dict):
        facet = facets["spannercg"]
        data = facet.get("data")
        if isinstance(data, dict) and data.get("schema") == SPANNERCG_SCHEMA:
            return data, dict(facet.get("coverage") or {})
    raise TargetFailure(
        "malformed",
        "Expected spannercg envelope or arch_core.spannercg/1 data object",
        operation="spannercg_query",
    )


def _match_symbol_name(candidate: str, raw_candidate: str | None, query: str) -> bool:
    q = query.strip()
    if not q:
        return False
    if candidate == q or candidate.endswith("." + q):
        return True
    if raw_candidate and (raw_candidate == q or raw_candidate.endswith("." + q)):
        return True
    return False


def _match_module_name(edge: dict[str, Any], query: str) -> bool:
    q = query.strip()
    if not q:
        return False
    mod = str(edge.get("module") or "")
    tgt = str(edge.get("to_target") or "")
    return (
        mod == q
        or mod.startswith(q + ".")
        or mod.endswith("." + q)
        or tgt == q
        or tgt.startswith(q + ".")
        or tgt.endswith("." + q)
    )


def _base_query_meta(data: dict[str, Any], cov: dict[str, Any]) -> dict[str, Any]:
    return {
        "tree_sha256": data.get("tree_sha256"),
        "coverage_status": cov.get("status", "unknown"),
        "absence_claimable": False,
        "absence_reasons": list(data.get("absence_reasons") or [_STATIC_ABSENCE_REASON]),
        "unparsed_file_count": int(data.get("unparsed_file_count", 0)),
        "unparsed_files": list(data.get("unparsed_files") or []),
    }


def query_who_calls(index_or_env: dict[str, Any], target_symbol: str) -> dict[str, Any]:
    """Return all static call sites invoking ``target_symbol``, never over-claiming absence."""
    if not isinstance(target_symbol, str) or not target_symbol.strip():
        raise TargetFailure("selection", "target_symbol must be a non-empty string", operation="query_who_calls")
    data, cov = _extract_graph_data(index_or_env)
    matches = [
        edge
        for edge in data.get("calls") or []
        if _match_symbol_name(str(edge.get("callee") or ""), edge.get("raw_callee"), target_symbol)
    ]
    return {
        "schema": SPANNERCG_QUERY_SCHEMA,
        "query_kind": "who_calls",
        "target": target_symbol.strip(),
        "match_count": len(matches),
        "answer_state": "found" if matches else "unknown",
        "callers": matches,
        **_base_query_meta(data, cov),
    }


def query_what_imports(index_or_env: dict[str, Any], target_module: str) -> dict[str, Any]:
    """Return all static import edges referencing ``target_module``, never over-claiming absence."""
    if not isinstance(target_module, str) or not target_module.strip():
        raise TargetFailure("selection", "target_module must be a non-empty string", operation="query_what_imports")
    data, cov = _extract_graph_data(index_or_env)
    matches = [
        edge
        for edge in data.get("imports") or []
        if _match_module_name(edge, target_module)
    ]
    return {
        "schema": SPANNERCG_QUERY_SCHEMA,
        "query_kind": "what_imports",
        "target": target_module.strip(),
        "match_count": len(matches),
        "answer_state": "found" if matches else "unknown",
        "importers": matches,
        **_base_query_meta(data, cov),
    }


def query_symbol(index_or_env: dict[str, Any], symbol_name: str) -> dict[str, Any]:
    """Return symbol definitions, incoming callers, and outgoing calls for ``symbol_name``."""
    if not isinstance(symbol_name, str) or not symbol_name.strip():
        raise TargetFailure("selection", "symbol_name must be a non-empty string", operation="query_symbol")
    data, cov = _extract_graph_data(index_or_env)
    defs = [
        sym
        for sym in data.get("symbols") or []
        if _match_symbol_name(str(sym.get("qname") or ""), sym.get("name"), symbol_name)
    ]
    def_qnames = {d["qname"] for d in defs}
    callers = [
        edge
        for edge in data.get("calls") or []
        if edge.get("callee") in def_qnames
        or _match_symbol_name(str(edge.get("callee") or ""), edge.get("raw_callee"), symbol_name)
    ]
    outgoing = [
        edge
        for edge in data.get("calls") or []
        if edge.get("caller") in def_qnames
        or _match_symbol_name(str(edge.get("caller") or ""), None, symbol_name)
    ]
    found = bool(defs or callers or outgoing)
    return {
        "schema": SPANNERCG_QUERY_SCHEMA,
        "query_kind": "symbol",
        "target": symbol_name.strip(),
        "answer_state": "found" if found else "unknown",
        "definitions": defs,
        "callers": callers,
        "outgoing_calls": outgoing,
        **_base_query_meta(data, cov),
    }


def query_code_graph(
    index_or_env: dict[str, Any],
    *,
    callers: str | None = None,
    imports: str | None = None,
    symbol: str | None = None,
) -> dict[str, Any]:
    """Run one or more typed queries against a ``spannercg`` envelope or data dict."""
    if not any((callers, imports, symbol)):
        raise TargetFailure("selection", "Specify at least one of callers, imports, or symbol", operation="query_code_graph")
    data, cov = _extract_graph_data(index_or_env)
    results: dict[str, Any] = {}
    if callers:
        results["who_calls"] = query_who_calls(index_or_env, callers)
    if imports:
        results["what_imports"] = query_what_imports(index_or_env, imports)
    if symbol:
        results["symbol"] = query_symbol(index_or_env, symbol)
    return {
        "schema": SPANNERCG_QUERY_SCHEMA,
        "query_kind": "bundle",
        "results": results,
        **_base_query_meta(data, cov),
    }
