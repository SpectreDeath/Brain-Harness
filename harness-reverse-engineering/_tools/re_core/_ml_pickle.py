"""Strictly passive stdlib pickletools AST security auditor for .pkl and PyTorch .pt/.pth ZIP archives."""

from __future__ import annotations

import io
import pickletools
import zipfile
from typing import Any

from ._pkg_archives import is_unsafe_archive_path
from .envelope import CoverageDeclaration, make_facet, make_signature
from .io_guard import BudgetExceededError, Budgets, TargetFailure

_CRITICAL_GLOBALS: dict[str, set[str]] = {
    "os": {"system", "popen", "execl", "execve", "spawnv"},
    "posix": {"system", "popen", "execve"},
    "nt": {"system", "popen"},
    "subprocess": {"Popen", "run", "call", "check_output", "check_call"},
    "builtins": {"eval", "exec", "compile"},
    "__builtin__": {"eval", "exec", "compile"},
    "runpy": {"run_module", "run_path"},
    "pty": {"spawn"},
    "commands": {"getoutput", "getstatusoutput"},
}

_HIGH_GLOBALS: dict[str, set[str]] = {
    "builtins": {"__import__", "getattr", "open"},
    "__builtin__": {"__import__", "getattr", "open"},
    "importlib": {"import_module"},
    "importlib.util": {"spec_from_file_location"},
    "codecs": {"decode"},
    "ctypes": {"CDLL", "WinDLL", "windll", "cdll"},
    "socket": {"socket", "create_connection"},
    "webbrowser": {"open"},
    "urllib.request": {"urlopen"},
    "http.client": {"HTTPConnection", "HTTPSConnection"},
    "operator": {"attrgetter", "methodcaller"},
}


def _classify_global(mod: str, name: str) -> str | None:
    if name in _CRITICAL_GLOBALS.get(mod, ()):
        return "critical"
    if name in _HIGH_GLOBALS.get(mod, ()):
        return "high"
    return None


def scan_pickle_stream(raw: bytes, *, source_name: str, max_ops: int = 200_000) -> dict[str, Any]:
    """Statically disassemble pickle opcodes via stdlib pickletools without ever unpickling."""
    stack: list[Any] = []
    imports: list[dict[str, Any]] = []
    calls: list[dict[str, Any]] = []
    findings: list[dict[str, Any]] = []
    op_count = 0

    try:
        for opcode, arg, pos in pickletools.genops(io.BytesIO(raw)):
            op_count += 1
            if op_count > max_ops:
                raise BudgetExceededError("max_records", max_ops, op_count, operation="pickletools")
            oname = opcode.name
            if oname in ("INT", "BININT", "BININT1", "BININT2", "LONG", "LONG1", "LONG4", "FLOAT", "BINFLOAT",
                         "SHORT_BINUNICODE", "BINUNICODE", "UNICODE", "BINUNICODE8", "STRING", "BINSTRING", "SHORT_BINSTRING",
                         "BYTES", "BINBYTES", "SHORT_BINBYTES", "NONE", "NEWTRUE", "NEWFALSE"):
                stack.append(arg)
            elif oname == "MARK":
                stack.append(("__MARK__",))
            elif oname == "EMPTY_TUPLE":
                stack.append(())
            elif oname in ("TUPLE1", "TUPLE2", "TUPLE3"):
                k = int(oname[-1])
                items = stack[-k:] if len(stack) >= k else list(stack)
                del stack[-k:]
                stack.append(tuple(items))
            elif oname == "TUPLE":
                idx = next((i for i in range(len(stack) - 1, -1, -1) if stack[i] == ("__MARK__",)), -1)
                if idx >= 0:
                    tpl = tuple(stack[idx + 1 :])
                    del stack[idx:]
                    stack.append(tpl)
                else:
                    stack.append(())
            elif oname in ("POP", "POP_MARK"):
                if oname == "POP" and stack:
                    stack.pop()
                elif oname == "POP_MARK":
                    idx = next((i for i in range(len(stack) - 1, -1, -1) if stack[i] == ("__MARK__",)), -1)
                    if idx >= 0:
                        del stack[idx:]
            elif oname == "DUP" and stack:
                stack.append(stack[-1])
            elif oname == "GLOBAL" and isinstance(arg, str):
                parts = arg.split(" ", 1)
                mod, attr = (parts[0], parts[1]) if len(parts) == 2 else (arg, "")
                sym = {"kind": "global", "module": mod, "name": attr}
                imports.append({"module": mod, "name": attr, "offset": pos})
                sev = _classify_global(mod, attr)
                if sev:
                    findings.append({"severity": sev, "source": source_name, "offset": pos, "module": mod, "name": attr, "op": oname})
                stack.append(sym)
            elif oname == "STACK_GLOBAL":
                attr = stack.pop() if stack else "?"
                mod = stack.pop() if stack else "?"
                mod_s, attr_s = str(mod), str(attr)
                imports.append({"module": mod_s, "name": attr_s, "offset": pos})
                sev = _classify_global(mod_s, attr_s)
                if sev:
                    findings.append({"severity": sev, "source": source_name, "offset": pos, "module": mod_s, "name": attr_s, "op": oname})
                stack.append({"kind": "global", "module": mod_s, "name": attr_s})
            elif oname in ("REDUCE", "NEWOBJ", "NEWOBJ_EX"):
                args_val = stack.pop() if stack else ()
                fn_val = stack.pop() if stack else {}
                if isinstance(fn_val, dict) and fn_val.get("kind") == "global":
                    mod_s, attr_s = fn_val["module"], fn_val["name"]
                    calls.append({"offset": pos, "callable": f"{mod_s}.{attr_s}", "args_preview": repr(args_val)[:120]})
                stack.append({"kind": "call_result", "fn": fn_val})
            elif oname == "INST" and isinstance(arg, str):
                parts = arg.split(" ", 1)
                mod, attr = (parts[0], parts[1]) if len(parts) == 2 else (arg, "")
                idx = next((i for i in range(len(stack) - 1, -1, -1) if stack[i] == ("__MARK__",)), -1)
                if idx >= 0:
                    del stack[idx:]
                imports.append({"module": mod, "name": attr, "offset": pos})
                calls.append({"offset": pos, "callable": f"{mod}.{attr}", "op": "INST"})
                sev = _classify_global(mod, attr)
                if sev:
                    findings.append({"severity": sev, "source": source_name, "offset": pos, "module": mod, "name": attr, "op": "INST"})
                stack.append({"kind": "inst_result"})
            elif oname == "STOP":
                break
    except ValueError as exc:
        raise TargetFailure("malformed", f"Malformed pickle opcode stream in {source_name}: {exc}", format="pickle") from exc

    return {
        "source": source_name,
        "opcode_count": op_count,
        "import_count": len(imports),
        "imports": imports[:200],
        "call_count": len(calls),
        "calls": calls[:200],
        "finding_count": len(findings),
        "findings": findings,
    }


def inspect_pickle_or_pt_bytes(raw: bytes, *, budgets: Budgets) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Audit raw .pkl OR PyTorch ZIP (.pt/.pth/.npz) containing pickle streams strictly passively."""
    stream_reports: list[dict[str, Any]] = []
    unsafe_paths: list[str] = []
    extra_meta: dict[str, Any] = {}

    if raw[:4] == b"PK\x03\x04":
        try:
            with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
                infos = zf.infolist()
                if len(infos) > budgets.max_members:
                    raise BudgetExceededError("max_members", budgets.max_members, len(infos), operation="pt_zip")
                extra_meta["zip_member_count"] = len(infos)
                extra_meta["data_blob_count"] = sum(1 for info in infos if "/data/" in info.filename.replace("\\", "/"))
                for info in infos:
                    if is_unsafe_archive_path(info.filename):
                        unsafe_paths.append(info.filename)
                        continue
                    low = info.filename.lower()
                    if low.endswith((".pkl", ".pickle")) or low == "version" or low.endswith("/version"):
                        if info.file_size > budgets.max_member_bytes:
                            raise BudgetExceededError("max_member_bytes", budgets.max_member_bytes, info.file_size, operation="pt_member")
                        data = zf.read(info.filename)
                        if low == "version" or low.endswith("/version"):
                            extra_meta["pytorch_format_version"] = data.decode("utf-8", errors="replace").strip()
                        else:
                            stream_reports.append(scan_pickle_stream(data, source_name=info.filename, max_ops=budgets.max_records * 20))
        except zipfile.BadZipFile as exc:
            raise TargetFailure("malformed", f"Corrupt ZIP/PyTorch container: {exc}", format="pytorch-zip") from exc
        kind = "pytorch-pickle-zip"
    else:
        stream_reports.append(scan_pickle_stream(raw, source_name="root", max_ops=budgets.max_records * 20))
        kind = "python-pickle"

    all_findings = [f for rep in stream_reports for f in rep["findings"]]
    critical_cnt = sum(1 for f in all_findings if f["severity"] == "critical")
    high_cnt = sum(1 for f in all_findings if f["severity"] == "high")
    summary = {
        "container": kind,
        "streams_scanned": len(stream_reports),
        "unsafe_zip_paths": unsafe_paths,
        "finding_count": len(all_findings),
        "critical_count": critical_cnt,
        "high_count": high_cnt,
        "verdict": "dangerous" if (critical_cnt or high_cnt or unsafe_paths) else "benign_opcodes_only",
        **extra_meta,
    }
    facets = [
        make_facet("pickle_audit_summary", summary),
        make_facet("pickle_findings", all_findings, item_count=len(all_findings)),
        make_facet("pickle_streams", stream_reports, item_count=len(stream_reports)),
    ]
    sigs = [make_signature("security", "pickle_ast_audit", {"critical": critical_cnt, "high": high_cnt, "zip_slip": len(unsafe_paths)})]
    return kind, f"{kind} ({len(all_findings)} AST findings)", facets, sigs
