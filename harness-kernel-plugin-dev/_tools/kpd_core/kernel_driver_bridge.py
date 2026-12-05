"""Kernel driver facet consumer (bridges re_core inspect_kernel_driver_deep into ABI/GPL gates)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_json

_DANGEROUS_WDM_APIS = frozenset({"MmMapIoSpace", "ZwOpenSection", "KeInsertQueueApc", "ExAllocatePool"})


def audit_kernel_driver_facet(
    payload: dict[str, Any],
    *,
    source_label: str = "<driver_facet>",
) -> dict[str, Any]:
    """Consume re_core kernel-driver facets (.ko ksymtab/modinfo or .sys WDM/WDF/NDIS) and run policy checks."""
    if not isinstance(payload, dict):
        raise TargetFailure("malformed", "Kernel driver facet payload must be a JSON object", operation="audit_kernel_driver_facet", path=source_label)

    # Accept either a full re_core.envelope/1 or direct kernel_driver facet data dict
    facets_in = payload.get("facets") or {}
    drv_data = ((facets_in.get("kernel_driver") or {}).get("data")) if facets_in else payload
    if not isinstance(drv_data, dict):
        raise TargetFailure("malformed", "Missing kernel_driver facet data", operation="audit_kernel_driver_facet", path=source_label)

    drv_kind = str(drv_data.get("driver_kind") or drv_data.get("kind") or "unknown").lower()
    modinfo = drv_data.get("modinfo") or {}
    license_str = str(modinfo.get("license") or drv_data.get("license") or "unknown")
    gpl_syms = list(drv_data.get("ksymtab_gpl") or [])
    win_apis = list(drv_data.get("windows_apis") or drv_data.get("imports") or [])

    warnings: list[str] = []
    if drv_kind in ("linux_ko", "ko", "elf_ko") and gpl_syms and "GPL" not in license_str.upper():
        warnings.append(f"Linux .ko declares __ksymtab_gpl symbols ({len(gpl_syms)}) with non-GPL license {license_str!r}.")

    risky_apis = sorted(api for api in win_apis if str(api) in _DANGEROUS_WDM_APIS)
    if risky_apis:
        warnings.append(f"Windows driver imports high-privilege memory/APC APIs: {risky_apis}")

    facets = {
        "kernel_driver_policy": make_facet(
            "kernel_driver_policy",
            {
                "driver_kind": drv_kind,
                "license": license_str,
                "ksymtab_gpl_count": len(gpl_syms),
                "windows_api_count": len(win_apis),
                "risky_windows_apis": risky_apis,
                "warning_count": len(warnings),
                "warnings": warnings,
                "upstream_evidence_id": payload.get("evidence_id"),
            },
            coverage=CoverageDeclaration.complete("driver"),
            item_count=1,
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="kernel_driver_policy",
        facets=facets,
        signatures=[make_signature("kernel_driver", drv_kind, {"warnings": len(warnings)})],
        source_mode="offline_capture",
        sha256=sha256_hex(json.dumps(drv_data, sort_keys=True, default=str)),
    )


def audit_kernel_driver_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    return audit_kernel_driver_facet(bounded_read_json(path, b.max_bytes, operation="audit_kernel_driver_file"), source_label=str(path))
