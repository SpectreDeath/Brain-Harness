"""Passive Phase 9 standalone runtime, Electron fuses, V8 cache, macOS pkg & game bundle orchestrator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ._bnd_bytecode import inspect_hermes_bytecode_bytes, inspect_lua_bytecode_bytes
from ._bnd_electron import inspect_electron_fuses_bytes
from ._bnd_games import (
    inspect_godot_pck_bytes,
    inspect_il2cpp_bytes,
    inspect_unityfs_bytes,
    inspect_wxapkg_bytes,
)
from ._bnd_standalone import (
    inspect_macos_pkg_bytes,
    inspect_standalone_runtime_bytes,
    inspect_v8_cache_bytes,
)
from .envelope import build_envelope, make_artifact
from .io_guard import Budgets, bounded_read_bytes, sanitize_path, sha256_file


def _wrap(path: Path, raw: bytes, kind: str, summary: str, facets: list[dict[str, Any]], sigs: list[dict[str, Any]], tool: str, budgets: Budgets) -> dict[str, Any]:
    digest = sha256_file(path, max_bytes=budgets.max_bytes, operation=tool)
    art = make_artifact(sanitize_path(path), digest, len(raw), kind, summary)
    return build_envelope(artifact=art, facets={f["name"]: f for f in facets}, signatures=sigs, tool=tool, budgets=budgets)


def inspect_electron_fuses(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="electron_fuses")
    kind, summary, facets, sigs = inspect_electron_fuses_bytes(raw)
    return _wrap(p, raw, kind, summary, facets, sigs, "bundle_audit.electron_fuses", b)


def inspect_standalone_runtime(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="standalone_runtime")
    kind, summary, facets, sigs = inspect_standalone_runtime_bytes(raw, max_records=b.max_records)
    return _wrap(p, raw, kind, summary, facets, sigs, "bundle_audit.standalone", b)


def inspect_v8_cache(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="v8_cache")
    kind, summary, facets, sigs = inspect_v8_cache_bytes(raw)
    return _wrap(p, raw, kind, summary, facets, sigs, "bundle_audit.v8_cache", b)


def inspect_macos_pkg(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="macos_pkg")
    kind, summary, facets, sigs = inspect_macos_pkg_bytes(raw, max_records=b.max_records, max_decomp=b.max_member_bytes)
    return _wrap(p, raw, kind, summary, facets, sigs, "bundle_audit.macos_pkg", b)


def inspect_il2cpp_metadata(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="il2cpp")
    kind, summary, facets, sigs = inspect_il2cpp_bytes(raw)
    return _wrap(p, raw, kind, summary, facets, sigs, "bundle_audit.il2cpp", b)


def inspect_unityfs(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="unityfs")
    kind, summary, facets, sigs = inspect_unityfs_bytes(raw)
    return _wrap(p, raw, kind, summary, facets, sigs, "bundle_audit.unityfs", b)


def inspect_godot_pck(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="godot_pck")
    kind, summary, facets, sigs = inspect_godot_pck_bytes(raw, max_records=b.max_records)
    return _wrap(p, raw, kind, summary, facets, sigs, "bundle_audit.godot_pck", b)


def inspect_wxapkg(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="wxapkg")
    kind, summary, facets, sigs = inspect_wxapkg_bytes(raw, max_records=b.max_records)
    return _wrap(p, raw, kind, summary, facets, sigs, "bundle_audit.wxapkg", b)


def inspect_hermes_bytecode(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Recognize React Native Hermes bytecode headers with explicit partial coverage (#15135)."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="hermes_bytecode")
    kind, summary, facets, sigs = inspect_hermes_bytecode_bytes(raw)
    return _wrap(p, raw, kind, summary, facets, sigs, "bundle_audit.hermes_bytecode", b)


def inspect_lua_bytecode(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Recognize precompiled Lua / LuaJIT bytecode headers (#18416)."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="lua_bytecode")
    kind, summary, facets, sigs = inspect_lua_bytecode_bytes(raw)
    return _wrap(p, raw, kind, summary, facets, sigs, "bundle_audit.lua_bytecode", b)
