"""Static Hermes JavaScript bytecode & Lua / LuaJIT bytecode recognizer (stdlib only)."""

from __future__ import annotations

import struct
from typing import Any

from .envelope import CoverageDeclaration, make_facet, make_signature
from .io_guard import TargetFailure

HERMES_BYTECODE_MAGIC = b"\xc6\x1f\xbc\x03\xc1\x03\x19\x1f"
LUA_BYTECODE_MAGIC = b"\x1bLua"
LUAJIT_MAGIC = b"\x1bLJ"


def is_hermes_bytecode(data: bytes) -> bool:
    return len(data) >= len(HERMES_BYTECODE_MAGIC) and data[: len(HERMES_BYTECODE_MAGIC)] == HERMES_BYTECODE_MAGIC


def is_lua_bytecode(data: bytes) -> bool:
    return data.startswith(LUA_BYTECODE_MAGIC) or data.startswith(LUAJIT_MAGIC)


def inspect_hermes_bytecode_bytes(data: bytes) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Recognize Hermes bytecode headers and declare partial unanalyzed-JS coverage (#15135)."""
    if not is_hermes_bytecode(data):
        raise TargetFailure("unrecognized", "missing Hermes bytecode magic", format="hermes-bytecode")
    if len(data) < 64:
        raise TargetFailure("truncated", "Hermes bytecode header < 64 bytes", format="hermes-bytecode", offset=0, available_bytes=len(data), required_bytes=64)

    version = struct.unpack_from("<I", data, 8)[0]
    source_hash = data[12:32].hex()
    file_length = struct.unpack_from("<I", data, 32)[0]
    global_code_index, func_count, str_count = struct.unpack_from("<III", data, 36)

    payload = {
        "format": "hermes-bytecode",
        "bytecode_version": version,
        "source_hash_sha1": source_hash,
        "declared_file_length": file_length,
        "actual_size_bytes": len(data),
        "global_code_index": global_code_index,
        "function_count": func_count,
        "string_count": str_count,
        "disassembled": False,
    }
    cov = CoverageDeclaration.partial(0, scope="root", truncated=False)
    facets = [make_facet("hermes_bytecode", payload, coverage=cov, item_count=func_count)]
    sigs = [make_signature("format", "hermes-bytecode", {"version": version, "functions": func_count})]
    return "hermes-bytecode", f"Hermes Bytecode v{version} ({func_count} functions, header-only)", facets, sigs


def inspect_lua_bytecode_bytes(data: bytes) -> tuple[str, str, list[dict[str, Any]], list[dict[str, Any]]]:
    """Recognize precompiled standard Lua (5.x) or LuaJIT bytecode headers (#18416)."""
    if data.startswith(LUAJIT_MAGIC):
        if len(data) < 5:
            raise TargetFailure("truncated", "LuaJIT bytecode header < 5 bytes", format="lua-bytecode", available_bytes=len(data), required_bytes=5)
        ver = data[3]
        flags = data[4]
        payload = {
            "format": "lua-bytecode",
            "vm": "luajit",
            "version_byte": ver,
            "is_big_endian": bool(flags & 0x01),
            "stripped": bool(flags & 0x02),
            "has_ffi": bool(flags & 0x04),
            "disassembled": False,
        }
        cov = CoverageDeclaration.partial(0, scope="root", truncated=False)
        return (
            "lua-bytecode",
            f"LuaJIT Bytecode (v{ver}, stripped={payload['stripped']})",
            [make_facet("lua_bytecode", payload, coverage=cov, item_count=1)],
            [make_signature("format", "lua-bytecode", {"vm": "luajit", "version": ver})],
        )

    if data.startswith(LUA_BYTECODE_MAGIC):
        if len(data) < 12:
            raise TargetFailure("truncated", "Lua bytecode header < 12 bytes", format="lua-bytecode", available_bytes=len(data), required_bytes=12)
        ver = data[4]
        fmt_ver = data[5]
        major, minor = (ver >> 4) & 0xF, ver & 0xF
        payload = {
            "format": "lua-bytecode",
            "vm": "lua",
            "lua_version": f"{major}.{minor}",
            "format_version": fmt_ver,
            "disassembled": False,
        }
        cov = CoverageDeclaration.partial(0, scope="root", truncated=False)
        return (
            "lua-bytecode",
            f"Lua {major}.{minor} Precompiled Bytecode (fmt={fmt_ver})",
            [make_facet("lua_bytecode", payload, coverage=cov, item_count=1)],
            [make_signature("format", "lua-bytecode", {"vm": "lua", "version": f"{major}.{minor}"})],
        )

    raise TargetFailure("unrecognized", "missing Lua/LuaJIT bytecode magic", format="lua-bytecode")
