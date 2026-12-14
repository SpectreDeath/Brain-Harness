# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for passive firmware & embedded forensics.

Delegates to `_tools/re_core/firmware_forensics.py` (pure Python stdlib, offline,
strictly passive/non-executing).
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

from re_core.firmware_carve import (
    carve_firmware_regions,
    inspect_boot_or_flash,
    inspect_fit_image,
    inspect_gpu_shader,
    inspect_romfs_image,
    inspect_ubi_image,
)
from re_core.firmware_forensics import (
    inspect_devicetree,
    inspect_firmware_arch_candidates,
    inspect_firmware_image,
    inspect_image4,
    inspect_uefi_nvram,
    inspect_vector_table,
)
from re_core.io_guard import Budgets, configure_utf8_streams, emit_json, guarded


@click.group(help="Passive firmware & embedded forensics (DTB/DTBO, vector tables, Image4, UEFI _FVH, iHex, SREC, UF2).")
def cli() -> None:
    configure_utf8_streams()


@cli.command("dtb")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@click.option("--max-bytes", type=int, default=64 * 1024 * 1024, show_default=True)
@click.option("--max-records", type=int, default=10_000, show_default=True)
@guarded
def cmd_dtb(target: Path, output: Path | None, max_bytes: int, max_records: int) -> None:
    """Inspect a Devicetree FDT (.dtb) or Android DTBO image."""
    payload: dict[str, Any] = inspect_devicetree(target, budgets=Budgets(max_bytes=max_bytes, max_records=max_records))
    emit_json(payload, output)


@cli.command("vectors")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--arch", required=True, help="Cortex-M (armv6-m/armv7-m/armv8-m.main) or RISC-V (rv32-mtvec/rv64-clic).")
@click.option("--base-address", default="0", show_default=True, help="Flash/RAM base address (decimal or 0x hex).")
@click.option("--table-offset", type=int, default=0, show_default=True)
@click.option("--max-entries", type=int, default=64, show_default=True)
@click.option("--svd", "svd_path", type=click.Path(exists=True, dir_okay=False, path_type=Path), default=None, help="Optional CMSIS-SVD XML file for IRQ naming.")
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_vectors(
    target: Path,
    arch: str,
    base_address: str,
    table_offset: int,
    max_entries: int,
    svd_path: Path | None,
    output: Path | None,
) -> None:
    """Inspect an ARM Cortex-M or RISC-V firmware vector table."""
    payload = inspect_vector_table(
        target,
        arch=arch,
        base_address=int(base_address, 0),
        table_offset=table_offset,
        max_entries=max_entries,
        svd_xml_path=svd_path,
    )
    emit_json(payload, output)


@cli.command("image4")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_image4(target: Path, output: Path | None) -> None:
    """Inspect an Apple Image4 (IMG4 / IM4P / IM4M) DER container safely."""
    payload = inspect_image4(target)
    emit_json(payload, output)


@cli.command("image")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_image(target: Path, output: Path | None) -> None:
    """Auto-detect and inspect DTB/DTBO, Image4, UEFI _FVH, UF2, Intel HEX, or Motorola S-Record."""
    payload = inspect_firmware_image(target)
    emit_json(payload, output)


@cli.command("carve")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--window-size", type=int, default=1024, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_carve(target: Path, window_size: int, output: Path | None) -> None:
    """Scan monolithic flash images for entropy changepoints and SquashFS/CramFS/XZ/Zstd/uImage signatures."""
    emit_json(carve_firmware_regions(target, window_size=window_size, budgets=Budgets()), output)


@cli.command("boot")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_boot(target: Path, output: Path | None) -> None:
    """Inspect Android bootimg/vbmeta/sparse/OTA CrAU, uImage/FIT, MCUboot, ESP32, bFLT, or Qualcomm MBN."""
    emit_json(inspect_boot_or_flash(target, budgets=Budgets()), output)


@cli.command("arch-candidates")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--max-scan-bytes", type=int, default=4 * 1024 * 1024, show_default=True, help="Contiguous prefix scan window in bytes (64..64MiB).")
@click.option("--max-bytes", type=int, default=64 * 1024 * 1024, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_arch_candidates(target: Path, max_scan_bytes: int, max_bytes: int, output: Path | None) -> None:
    """Suggest CPU architecture, endianness, and Cortex-M load-base candidates for headerless blobs."""
    emit_json(
        inspect_firmware_arch_candidates(target, max_scan_bytes=max_scan_bytes, budgets=Budgets(max_bytes=max_bytes)),
        output,
    )


@cli.command("fit")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_fit(target: Path, output: Path | None) -> None:
    """Inspect U-Boot FIT (Flattened Image Tree) /images and /configurations nodes."""
    emit_json(inspect_fit_image(target, budgets=Budgets()), output)


@cli.command("gpu-shader")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_gpu_shader(target: Path, output: Path | None) -> None:
    """Inspect SPIR-V, DXBC/DXIL, Metal MTLB, or CUDA/AMDGPU shader headers."""
    emit_json(inspect_gpu_shader(target, budgets=Budgets()), output)


@cli.command("ubi")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_ubi(target: Path, output: Path | None) -> None:
    """Inspect Linux UBI (UBI#) NAND flash images and reassemble volume digests."""
    emit_json(inspect_ubi_image(target, budgets=Budgets()), output)


@cli.command("nvram")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_nvram(target: Path, output: Path | None) -> None:
    """Inspect TianoCore EDK2 variable stores and AMI NVAR variable chains."""
    emit_json(inspect_uefi_nvram(target, budgets=Budgets()), output)


@cli.command("romfs")
@click.argument("target", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_romfs(target: Path, output: Path | None) -> None:
    """Inspect Linux -rom1fs- filesystem images without mounting or extraction."""
    emit_json(inspect_romfs_image(target, budgets=Budgets()), output)


if __name__ == "__main__":
    cli()
