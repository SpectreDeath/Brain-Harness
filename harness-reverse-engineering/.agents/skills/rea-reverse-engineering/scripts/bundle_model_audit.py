# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for AI model artifacts, pickle AST auditing & standalone bundle forensics.

Delegates cleanly to `_tools/re_core/model_audit.py` and `_tools/re_core/bundle_audit.py`
(pure Python stdlib, strictly passive/non-executing).
"""

from __future__ import annotations

from pathlib import Path
import sys
from typing import Any

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from re_core.bundle_audit import (
    inspect_electron_fuses,
    inspect_godot_pck,
    inspect_il2cpp_metadata,
    inspect_macos_pkg,
    inspect_standalone_runtime,
    inspect_unityfs,
    inspect_v8_cache,
    inspect_wxapkg,
)
from re_core.io_guard import Budgets, configure_utf8_streams, emit_json, guarded
from re_core.model_audit import audit_pickle_artifact, inspect_model_artifact


@click.group(help="Passive AI model header/pickle AST auditing & standalone/game bundle forensics.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("model")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--hash", "hash_mode", type=click.Choice(["header", "full"]), default="header", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_model(target: Path, hash_mode: str, output: Path | None) -> None:
    """Zero-copy inspect GGUF v2/v3 or safetensors metadata and tensor directories."""
    payload: dict[str, Any] = inspect_model_artifact(target, hash_mode=hash_mode, budgets=Budgets())
    emit_json(payload, output)


@cli.command("pickle-audit")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_pickle_audit(target: Path, output: Path | None) -> None:
    """Passively disassemble .pkl/.pt/.pth streams via pickletools AST without unpickling."""
    payload = audit_pickle_artifact(target, budgets=Budgets())
    emit_json(payload, output)


@cli.command("electron-fuses")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_electron_fuses(target: Path, output: Path | None) -> None:
    """Read Electron fuse wires passively across ELF, PE, and Mach-O thin/FAT slices."""
    emit_json(inspect_electron_fuses(target, budgets=Budgets()), output)


@cli.command("standalone")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_standalone(target: Path, output: Path | None) -> None:
    """Inspect .NET single-file, Node SEA, Deno, and Bun standalone executable trailers."""
    emit_json(inspect_standalone_runtime(target, budgets=Budgets()), output)


@cli.command("v8-cache")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_v8_cache(target: Path, output: Path | None) -> None:
    """Inspect V8 code cache (.jsc) header hashes without deserializing."""
    emit_json(inspect_v8_cache(target, budgets=Budgets()), output)


@cli.command("macos-pkg")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_macos_pkg(target: Path, output: Path | None) -> None:
    """Inspect macOS XAR/.pkg header and XXE-safe XML TOC passively."""
    emit_json(inspect_macos_pkg(target, budgets=Budgets()), output)


@cli.command("il2cpp")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_il2cpp(target: Path, output: Path | None) -> None:
    """Inspect Unity IL2CPP global-metadata.dat table directory."""
    emit_json(inspect_il2cpp_metadata(target, budgets=Budgets()), output)


@cli.command("unityfs")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_unityfs(target: Path, output: Path | None) -> None:
    """Inspect UnityFS AssetBundle header."""
    emit_json(inspect_unityfs(target, budgets=Budgets()), output)


@cli.command("godot-pck")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_godot_pck(target: Path, output: Path | None) -> None:
    """Inspect Godot GDPC resource container header & TOC."""
    emit_json(inspect_godot_pck(target, budgets=Budgets()), output)


@cli.command("wxapkg")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_wxapkg(target: Path, output: Path | None) -> None:
    """Inspect WeChat .wxapkg mini-program container index."""
    emit_json(inspect_wxapkg(target, budgets=Budgets()), output)


if __name__ == "__main__":
    cli()
