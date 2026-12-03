"""Passive WebAssembly (WASM) module parser for ``binary_forensics`` (private; stdlib only)."""

from __future__ import annotations

import struct
from typing import Any

from .envelope import CoverageDeclaration, make_facet
from .io_guard import BudgetExceededError, TargetFailure

FMT = "wasm"
WASM_MAGIC = b"\x00asm"
WASM_HEADER = b"\x00asm\x01\x00\x00\x00"

SECTION_NAMES: dict[int, str] = {
    0: "custom",
    1: "type",
    2: "import",
    3: "function",
    4: "table",
    5: "memory",
    6: "global",
    7: "export",
    8: "start",
    9: "element",
    10: "code",
    11: "data",
    12: "datacount",
}

EXTERNAL_KINDS: dict[int, str] = {
    0: "func",
    1: "table",
    2: "memory",
    3: "global",
}


def _uvarint(data: bytes, pos: int, end: int, *, field: str) -> tuple[int, int]:
    """Decode unsigned LEB128 integer strictly within ``[pos, end)``."""
    val = 0
    shift = 0
    while True:
        if pos >= end:
            raise TargetFailure("truncated", f"truncated LEB128 for {field}", format=FMT, offset=pos, field=field)
        byte = data[pos]
        pos += 1
        val |= (byte & 0x7F) << shift
        if (byte & 0x80) == 0:
            return val, pos
        shift += 7
        if shift > 63:
            raise TargetFailure("malformed", f"overlong LEB128 for {field}", format=FMT, offset=pos, field=field)


def _read_name(data: bytes, pos: int, end: int, *, field: str) -> tuple[str, int]:
    nlen, pos = _uvarint(data, pos, end, field=f"{field}.length")
    if pos + nlen > end:
        raise TargetFailure("truncated", f"truncated UTF-8 name for {field}", format=FMT, offset=pos, field=field)
    return data[pos : pos + nlen].decode("utf-8", errors="replace"), pos + nlen


def _skip_limits(data: bytes, pos: int, end: int, *, field: str) -> tuple[dict[str, Any], int]:
    if pos >= end:
        raise TargetFailure("truncated", f"truncated limits flags for {field}", format=FMT, offset=pos, field=field)
    flags = data[pos]
    pos += 1
    initial, pos = _uvarint(data, pos, end, field=f"{field}.initial")
    maximum: int | None = None
    if flags & 0x01:
        maximum, pos = _uvarint(data, pos, end, field=f"{field}.maximum")
    return {
        "initial": initial,
        "maximum": maximum,
        "shared": bool(flags & 0x02),
        "memory64": bool(flags & 0x04),
    }, pos


def parse_wasm_module(data: bytes, max_records: int = 10_000) -> dict[str, Any]:
    """Decode a WASM 1.0 binary into structured section, import, export, and memory metadata."""
    if len(data) < 8:
        raise TargetFailure("truncated", "WASM file shorter than 8-byte header", format=FMT, available_bytes=len(data), required_bytes=8)
    if data[:4] != WASM_MAGIC:
        raise TargetFailure("unrecognized", "missing WASM magic header \\0asm", format=FMT, offset=0)
    version = struct.unpack_from("<I", data, 4)[0]
    if version != 1:
        raise TargetFailure("unsupported", f"unsupported WASM binary version {version}", format=FMT, offset=4, field="version")

    total_len = len(data)
    pos = 8
    sections: list[dict[str, Any]] = []
    custom_sections: list[dict[str, Any]] = []
    imports: list[dict[str, Any]] = []
    exports: list[dict[str, Any]] = []
    memories: list[dict[str, Any]] = []
    warnings: list[str] = []

    type_count = 0
    defined_function_count = 0
    table_count = 0
    memory_count = 0
    global_count = 0
    start_function_index: int | None = None
    element_count = 0
    code_body_count = 0
    data_segment_count = 0
    declared_data_count: int | None = None

    has_dwarf = False
    has_name_section = False
    has_producers = False
    has_rust_dep_v0 = False

    while pos < total_len:
        if len(sections) >= max_records:
            raise BudgetExceededError("max_records", max_records, operation="wasm")
        sec_offset = pos
        sec_id = data[pos]
        pos += 1
        sec_len, pos = _uvarint(data, pos, total_len, field="section_size")
        sec_end = pos + sec_len
        if sec_end > total_len:
            raise TargetFailure(
                "truncated",
                f"WASM section {SECTION_NAMES.get(sec_id, sec_id)} overflows EOF",
                format=FMT,
                offset=sec_offset,
                available_bytes=total_len - pos,
                required_bytes=sec_len,
            )

        sec_kind = SECTION_NAMES.get(sec_id, f"unknown_{sec_id}")
        sec_rec: dict[str, Any] = {
            "id": sec_id,
            "kind": sec_kind,
            "offset": sec_offset,
            "payload_offset": pos,
            "payload_size": sec_len,
        }

        if sec_id == 0:
            cname, npos = _read_name(data, pos, sec_end, field="custom.name")
            sec_rec["custom_name"] = cname
            custom_sections.append({"name": cname, "payload_size": sec_end - npos, "offset": sec_offset})
            if cname.startswith(".debug_"):
                has_dwarf = True
            elif cname == "name":
                has_name_section = True
            elif cname == "producers":
                has_producers = True
            elif cname == ".dep-v0":
                has_rust_dep_v0 = True
        elif sec_id == 1:
            type_count, _ = _uvarint(data, pos, sec_end, field="type.count")
        elif sec_id == 2:
            cnt, cur = _uvarint(data, pos, sec_end, field="import.count")
            if len(imports) + cnt > max_records:
                raise BudgetExceededError("max_records", max_records, len(imports) + cnt, operation="wasm.imports")
            for idx in range(cnt):
                mod_name, cur = _read_name(data, cur, sec_end, field=f"import[{idx}].module")
                field_name, cur = _read_name(data, cur, sec_end, field=f"import[{idx}].field")
                if cur >= sec_end:
                    raise TargetFailure("truncated", f"truncated import descriptor at {idx}", format=FMT, offset=cur)
                kind_byte = data[cur]
                cur += 1
                kind = EXTERNAL_KINDS.get(kind_byte, f"unknown_{kind_byte}")
                desc: dict[str, Any] = {}
                if kind_byte == 0:
                    type_idx, cur = _uvarint(data, cur, sec_end, field=f"import[{idx}].typeidx")
                    desc["type_index"] = type_idx
                elif kind_byte == 1:
                    if cur >= sec_end:
                        raise TargetFailure("truncated", f"truncated table elemtype at import[{idx}]", format=FMT, offset=cur)
                    cur += 1
                    desc, cur = _skip_limits(data, cur, sec_end, field=f"import[{idx}].table")
                elif kind_byte == 2:
                    desc, cur = _skip_limits(data, cur, sec_end, field=f"import[{idx}].memory")
                elif kind_byte == 3:
                    if cur + 2 > sec_end:
                        raise TargetFailure("truncated", f"truncated global type at import[{idx}]", format=FMT, offset=cur)
                    desc["mutable"] = bool(data[cur + 1])
                    cur += 2
                else:
                    raise TargetFailure("malformed", f"invalid WASM import kind byte 0x{kind_byte:02x}", format=FMT, offset=cur - 1)
                imports.append({"module": mod_name, "field": field_name, "kind": kind, **desc})
        elif sec_id == 3:
            defined_function_count, _ = _uvarint(data, pos, sec_end, field="function.count")
        elif sec_id == 4:
            table_count, _ = _uvarint(data, pos, sec_end, field="table.count")
        elif sec_id == 5:
            memory_count, cur = _uvarint(data, pos, sec_end, field="memory.count")
            if memory_count > max_records:
                raise BudgetExceededError("max_records", max_records, memory_count, operation="wasm.memories")
            for idx in range(memory_count):
                mem_desc, cur = _skip_limits(data, cur, sec_end, field=f"memory[{idx}]")
                memories.append(mem_desc)
        elif sec_id == 6:
            global_count, _ = _uvarint(data, pos, sec_end, field="global.count")
        elif sec_id == 7:
            cnt, cur = _uvarint(data, pos, sec_end, field="export.count")
            if len(exports) + cnt > max_records:
                raise BudgetExceededError("max_records", max_records, len(exports) + cnt, operation="wasm.exports")
            for idx in range(cnt):
                exp_name, cur = _read_name(data, cur, sec_end, field=f"export[{idx}].name")
                if cur >= sec_end:
                    raise TargetFailure("truncated", f"truncated export kind at {idx}", format=FMT, offset=cur)
                kind_byte = data[cur]
                cur += 1
                exp_idx, cur = _uvarint(data, cur, sec_end, field=f"export[{idx}].index")
                exports.append({
                    "name": exp_name,
                    "kind": EXTERNAL_KINDS.get(kind_byte, f"unknown_{kind_byte}"),
                    "index": exp_idx,
                })
        elif sec_id == 8:
            start_function_index, _ = _uvarint(data, pos, sec_end, field="start.funcidx")
        elif sec_id == 9:
            element_count, _ = _uvarint(data, pos, sec_end, field="element.count")
        elif sec_id == 10:
            code_body_count, _ = _uvarint(data, pos, sec_end, field="code.count")
        elif sec_id == 11:
            data_segment_count, _ = _uvarint(data, pos, sec_end, field="data.count")
        elif sec_id == 12:
            declared_data_count, _ = _uvarint(data, pos, sec_end, field="datacount.count")
        else:
            warnings.append(f"unrecognized WASM section id {sec_id} at offset {sec_offset}")

        sections.append(sec_rec)
        pos = sec_end

    if code_body_count and defined_function_count and code_body_count != defined_function_count:
        warnings.append(f"function count ({defined_function_count}) != code body count ({code_body_count})")

    imported_function_count = sum(1 for imp in imports if imp["kind"] == "func")
    return {
        "version": version,
        "byte_length": total_len,
        "sections": sections,
        "custom_sections": custom_sections,
        "type_count": type_count,
        "imported_function_count": imported_function_count,
        "defined_function_count": defined_function_count,
        "total_function_count": imported_function_count + defined_function_count,
        "table_count": table_count,
        "memory_count": memory_count,
        "memories": memories,
        "global_count": global_count,
        "start_function_index": start_function_index,
        "element_count": element_count,
        "code_body_count": code_body_count,
        "data_segment_count": data_segment_count,
        "declared_data_count": declared_data_count,
        "imports": imports,
        "exports": exports,
        "has_dwarf": has_dwarf,
        "has_name_section": has_name_section,
        "has_producers": has_producers,
        "has_rust_dep_v0": has_rust_dep_v0,
        "warnings": warnings,
    }


def wasm_facets(parsed: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Convert parsed WASM module structure into standardized envelope facets."""
    warnings = parsed.get("warnings") or []
    cov = CoverageDeclaration.partial(omitted_count=0, truncated=False) if warnings else CoverageDeclaration.complete()

    module_data = {
        "version": parsed["version"],
        "byte_length": parsed["byte_length"],
        "section_count": len(parsed["sections"]),
        "sections": parsed["sections"],
        "custom_sections": parsed["custom_sections"],
        "type_count": parsed["type_count"],
        "imported_function_count": parsed["imported_function_count"],
        "defined_function_count": parsed["defined_function_count"],
        "total_function_count": parsed["total_function_count"],
        "table_count": parsed["table_count"],
        "memory_count": parsed["memory_count"],
        "memories": parsed["memories"],
        "global_count": parsed["global_count"],
        "start_function_index": parsed["start_function_index"],
        "element_count": parsed["element_count"],
        "code_body_count": parsed["code_body_count"],
        "data_segment_count": parsed["data_segment_count"],
        "declared_data_count": parsed["declared_data_count"],
        "has_dwarf": parsed["has_dwarf"],
        "has_name_section": parsed["has_name_section"],
        "has_producers": parsed["has_producers"],
        "has_rust_dep_v0": parsed["has_rust_dep_v0"],
        "warnings": warnings,
    }
    imports = parsed["imports"]
    exports = parsed["exports"]
    modules = sorted({imp["module"] for imp in imports})

    return {
        "wasm_module": make_facet("wasm_module", module_data, coverage=cov, item_count=len(parsed["sections"])),
        "wasm_imports": make_facet(
            "wasm_imports",
            {"imports": imports, "modules": modules, "import_count": len(imports)},
            coverage=CoverageDeclaration.complete(),
            item_count=len(imports),
        ),
        "wasm_exports": make_facet(
            "wasm_exports",
            {"exports": exports, "export_count": len(exports)},
            coverage=CoverageDeclaration.complete(),
            item_count=len(exports),
        ),
    }
