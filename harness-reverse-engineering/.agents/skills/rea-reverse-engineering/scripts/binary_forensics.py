# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for passive static binary forensics and SBOM extraction.

Delegates to the harness-local `_tools/re_core/binary_forensics.py` seam (pure Python stdlib,
zero external binaries, zero Prime coupling).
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

from re_core.binary_forensics import (
    analyze_elf_forensics,
    analyze_evm_bytecode,
    analyze_hardening,
    analyze_pe_forensics,
    analyze_wasm_forensics,
    extract_binary_sbom,
    inspect_binary,
    to_cyclonedx,
)
from re_core.io_guard import Budgets, configure_utf8_streams, emit_json, guarded
from re_core.native_deep import (
    compare_native_functions,
    inspect_elf_core_dump,
    inspect_kernel_driver_deep,
    inspect_native_initializers,
    inspect_pe_load_config,
    inspect_pe_rich_header,
    inspect_uniffi_library,
    inspect_unwind_ranges,
)

configure_utf8_streams()


def _budgets(max_bytes: int, max_records: int) -> Budgets:
    return Budgets(max_bytes=max_bytes, max_records=max_records)


def _apply_path_policy(payload: dict[str, Any], target: str, sanitize_paths: bool) -> dict[str, Any]:
    if not sanitize_paths and isinstance(payload.get("artifact"), dict):
        payload["artifact"]["path"] = str(Path(target).resolve())
    return payload


def _common_options(fn: Any) -> Any:
    fn = click.option("--output", type=click.Path(dir_okay=False, path_type=Path), default=None, help="Write JSON output to file")(fn)
    fn = click.option("--sanitize-paths/--no-sanitize-paths", default=True, help="Sanitize machine-local artifact paths")(fn)
    fn = click.option("--max-records", type=int, default=10_000, help="Maximum table/section/entry records")(fn)
    fn = click.option("--max-bytes", type=int, default=64 * 1024 * 1024, help="Maximum artifact bytes to read")(fn)
    return fn


@click.group()
def cli() -> None:
    """Passive static binary forensics (ELF, PE32/PE32+, Mach-O, Go/Rust SBOM)."""


@cli.command("inspect")
@click.argument("target")
@_common_options
@guarded
def inspect_cmd(target: str, max_bytes: int, max_records: int, sanitize_paths: bool, output: Path | None) -> None:
    """Run full passive binary forensics (hardening, imports/certs/elf, and SBOM)."""
    env = inspect_binary(target, budgets=_budgets(max_bytes, max_records))
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


@cli.command("hardening")
@click.argument("target")
@_common_options
@guarded
def hardening_cmd(target: str, max_bytes: int, max_records: int, sanitize_paths: bool, output: Path | None) -> None:
    """Inspect ELF, PE, or Mach-O binary mitigations (PIE/ASLR, NX/DEP, RELRO, CFG, CET/BTI, cryptid)."""
    env = analyze_hardening(target, budgets=_budgets(max_bytes, max_records))
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


@cli.command("pe-imports")
@click.argument("target")
@_common_options
@guarded
def pe_imports_cmd(target: str, max_bytes: int, max_records: int, sanitize_paths: bool, output: Path | None) -> None:
    """Inspect PE imports, delay-load imports, IAT RVAs, and pefile-compatible imphash."""
    env = analyze_pe_forensics(target, budgets=_budgets(max_bytes, max_records))
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


@cli.command("pe-certs")
@click.argument("target")
@_common_options
@guarded
def pe_certs_cmd(target: str, max_bytes: int, max_records: int, sanitize_paths: bool, output: Path | None) -> None:
    """Inspect PE WIN_CERTIFICATE security entries and overlay metadata."""
    env = analyze_pe_forensics(target, budgets=_budgets(max_bytes, max_records))
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


@cli.command("elf-info")
@click.argument("target")
@_common_options
@guarded
def elf_info_cmd(target: str, max_bytes: int, max_records: int, sanitize_paths: bool, output: Path | None) -> None:
    """Inspect ELF DT_NEEDED/SONAME/RPATH/RUNPATH, PT_NOTE/SHT_NOTE, and .ko module metadata."""
    env = analyze_elf_forensics(target, budgets=_budgets(max_bytes, max_records))
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


@cli.command("sbom")
@click.argument("target")
@click.option("--format", "out_format", type=click.Choice(["json", "cyclonedx"]), default="json", help="SBOM output format")
@_common_options
@guarded
def sbom_cmd(
    target: str,
    out_format: str,
    max_bytes: int,
    max_records: int,
    sanitize_paths: bool,
    output: Path | None,
) -> None:
    """Extract Go buildinfo and Rust cargo-auditable SBOMs (JSON or CycloneDX 1.5)."""
    env = extract_binary_sbom(target, budgets=_budgets(max_bytes, max_records))
    payload = to_cyclonedx(env) if out_format == "cyclonedx" else _apply_path_policy(env, target, sanitize_paths)
    emit_json(payload, output)


@cli.command("unwind")
@click.argument("target")
@_common_options
@guarded
def unwind_cmd(target: str, max_bytes: int, max_records: int, sanitize_paths: bool, output: Path | None) -> None:
    """Extract ELF .eh_frame/.eh_frame_hdr, PE .pdata, or Mach-O LC_FUNCTION_STARTS unwind ranges."""
    env = inspect_unwind_ranges(target, budgets=_budgets(max_bytes, max_records))
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


@cli.command("rich-header")
@click.argument("target")
@_common_options
@guarded
def rich_header_cmd(target: str, max_bytes: int, max_records: int, sanitize_paths: bool, output: Path | None) -> None:
    """Decode and checksum-verify MS PE Rich Header toolchain entries."""
    env = inspect_pe_rich_header(target, budgets=_budgets(max_bytes, max_records))
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


@cli.command("load-config")
@click.argument("target")
@_common_options
@guarded
def load_config_cmd(target: str, max_bytes: int, max_records: int, sanitize_paths: bool, output: Path | None) -> None:
    """Inspect PE IMAGE_LOAD_CONFIG_DIRECTORY (CFG GuardFlags, SecurityCookie, SEH tables)."""
    env = inspect_pe_load_config(target, budgets=_budgets(max_bytes, max_records))
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


@cli.command("initializers")
@click.argument("target")
@_common_options
@guarded
def initializers_cmd(target: str, max_bytes: int, max_records: int, sanitize_paths: bool, output: Path | None) -> None:
    """Extract native pre-main constructors, PE TLS callbacks, and Mach-O mod_init_func."""
    env = inspect_native_initializers(target, budgets=_budgets(max_bytes, max_records))
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


@cli.command("core-dump")
@click.argument("target")
@_common_options
@guarded
def core_dump_cmd(target: str, max_bytes: int, max_records: int, sanitize_paths: bool, output: Path | None) -> None:
    """Inspect Linux ELF ET_CORE PT_NOTE core dumps passively (NT_PRSTATUS, NT_FILE, NT_AUXV)."""
    env = inspect_elf_core_dump(target, budgets=_budgets(max_bytes, max_records))
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


@cli.command("driver-info")
@click.argument("target")
@_common_options
@guarded
def driver_info_cmd(target: str, max_bytes: int, max_records: int, sanitize_paths: bool, output: Path | None) -> None:
    """Inspect deep kernel driver metadata (.ko __ksymtab_gpl/aliases, .sys WDM/KMDF/NDIS)."""
    env = inspect_kernel_driver_deep(target, budgets=_budgets(max_bytes, max_records))
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


@cli.command("match-functions")
@click.argument("left_target")
@click.argument("right_target")
@_common_options
@guarded
def match_functions_cmd(left_target: str, right_target: str, max_bytes: int, max_records: int, sanitize_paths: bool, output: Path | None) -> None:
    """Compare stripped function ranges and prologue hashes across two native builds."""
    env = compare_native_functions(left_target, right_target, budgets=_budgets(max_bytes, max_records))
    emit_json(_apply_path_policy(env, left_target, sanitize_paths), output)


@cli.command("wasm")
@click.argument("target")
@_common_options
@guarded
def wasm_cmd(target: str, max_bytes: int, max_records: int, sanitize_paths: bool, output: Path | None) -> None:
    """Inspect a WebAssembly (.wasm) module passively for sections, imports, exports, and SBOM."""
    env = analyze_wasm_forensics(target, budgets=_budgets(max_bytes, max_records))
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


@cli.command("evm")
@click.argument("target")
@_common_options
@guarded
def evm_cmd(target: str, max_bytes: int, max_records: int, sanitize_paths: bool, output: Path | None) -> None:
    """Passively scan raw or hex EVM bytecode for PUSH4 selectors, security opcodes, and CBOR metadata."""
    env = analyze_evm_bytecode(target, budgets=_budgets(max_bytes, max_records))
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


@cli.command("uniffi-inspect")
@click.argument("target")
@_common_options
@guarded
def uniffi_cmd(target: str, max_bytes: int, max_records: int, sanitize_paths: bool, output: Path | None) -> None:
    """Recover UniFFI FFI namespaces, contract versions, checksums, and uniffi_meta records cleanly."""
    env = inspect_uniffi_library(target, budgets=_budgets(max_bytes, max_records))
    emit_json(_apply_path_policy(env, target, sanitize_paths), output)


if __name__ == "__main__":
    cli()
