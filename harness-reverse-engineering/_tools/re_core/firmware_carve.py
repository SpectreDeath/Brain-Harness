"""Passive Phase 10 firmware carving, boot/flash images, U-Boot FIT & GPU shader orchestrator."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ._fw_boot import inspect_boot_flash_bytes, inspect_fit_bytes
from ._fw_carve import carve_firmware_bytes
from ._fw_gpu import inspect_gpu_shader_bytes
from ._fw_romfs import inspect_romfs_bytes
from ._fw_ubi import inspect_ubi_bytes
from .envelope import CoverageDeclaration, build_envelope, make_artifact, make_facet, make_signature
from .io_guard import Budgets, bounded_read_bytes, sanitize_path, sha256_file


def _wrap(path: Path, raw: bytes, kind: str, summary: str, facets: list[dict[str, Any]], sigs: list[dict[str, Any]], tool: str, budgets: Budgets) -> dict[str, Any]:
    digest = sha256_file(path, max_bytes=budgets.max_bytes, operation=tool)
    art = make_artifact(sanitize_path(path), digest, len(raw), kind, summary)
    return build_envelope(artifact=art, facets={f["name"]: f for f in facets}, signatures=sigs, tool=tool, budgets=budgets)


def carve_firmware_regions(path: str | Path, *, window_size: int = 1024, budgets: Budgets | None = None) -> dict[str, Any]:
    """Run Binwalk-style entropy changepoints + embedded signature carving cleanly in memory."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="carve")
    res = carve_firmware_bytes(raw, window_size=window_size, max_records=b.max_records)
    omitted_total = int(res["omitted_windows"]) + int(res["omitted_changepoints"]) + int(res["omitted_regions"])
    sum_cov = CoverageDeclaration.partial(omitted_count=omitted_total, scope="root", truncated=True) if omitted_total else CoverageDeclaration.complete("root")
    cp_omitted = int(res["omitted_windows"]) + int(res["omitted_changepoints"])
    cp_cov = CoverageDeclaration.partial(omitted_count=cp_omitted, scope="root", truncated=True) if cp_omitted else CoverageDeclaration.complete("root")
    reg_cov = CoverageDeclaration.partial(omitted_count=int(res["omitted_regions"]), scope="container-entries", truncated=True) if res["regions_truncated"] else CoverageDeclaration.complete("container-entries")
    facets = [
        make_facet("carve_summary", {k: v for k, v in res.items() if k not in ("changepoints", "carved_regions")}, coverage=sum_cov),
        make_facet("entropy_changepoints", res["changepoints"], coverage=cp_cov, item_count=len(res["changepoints"])),
        make_facet("carved_regions", res["carved_regions"], coverage=reg_cov, item_count=len(res["carved_regions"])),
    ]
    sigs = [make_signature("carve", "firmware_carve", {"regions": res["carved_region_count"], "changepoints": res["changepoint_count"]})]
    return _wrap(p, raw, "firmware-carve", f"Firmware carve ({res['carved_region_count']} regions, {res['changepoint_count']} changepoints)", facets, sigs, "firmware_forensics.carve", b)


def inspect_boot_or_flash(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="boot_flash")
    kind, summary, facets, sigs = inspect_boot_flash_bytes(raw, max_records=b.max_records)
    return _wrap(p, raw, kind, summary, facets, sigs, "firmware_forensics.boot", b)


def inspect_fit_image(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="fit")
    kind, summary, facets, sigs = inspect_fit_bytes(raw, max_records=b.max_records)
    return _wrap(p, raw, kind, summary, facets, sigs, "firmware_forensics.fit", b)


def inspect_gpu_shader(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="gpu_shader")
    kind, summary, facets, sigs = inspect_gpu_shader_bytes(raw)
    return _wrap(p, raw, kind, summary, facets, sigs, "firmware_forensics.gpu_shader", b)


def inspect_ubi_image(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Inspect a Linux UBI NAND flash image and reassemble volume digests in memory."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="ubi")
    kind, summary, facets, sigs = inspect_ubi_bytes(raw, max_records=b.max_records)
    return _wrap(p, raw, kind, summary, facets, sigs, "firmware_forensics.ubi", b)


def inspect_romfs_image(path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    """Passively inspect a Linux -rom1fs- filesystem image without mounting or following symlinks."""
    b = budgets or Budgets()
    p = Path(path)
    raw = bounded_read_bytes(p, b.max_bytes, operation="romfs")
    kind, summary, facets, sigs = inspect_romfs_bytes(raw, max_records=b.max_records)
    return _wrap(p, raw, kind, summary, facets, sigs, "firmware_forensics.romfs", b)
