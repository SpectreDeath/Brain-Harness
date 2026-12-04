"""CRS safety gates, geodesic math, and Web Mercator / tile transformations."""

from __future__ import annotations

import math
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature

EARTH_RADIUS_M = 6_378_137.0
MERCATOR_MAX_LAT = 85.05112877980659

KNOWN_CRS: dict[str, dict[str, Any]] = {
    "EPSG:4326": {"name": "WGS 84 Geographic", "units": "degree", "axis_order_trap": True, "metric_area_safe": False},
    "CRS:84": {"name": "WGS 84 Lon/Lat (OGC)", "units": "degree", "axis_order_trap": False, "metric_area_safe": False},
    "EPSG:3857": {"name": "WGS 84 / Pseudo-Mercator", "units": "metre", "axis_order_trap": False, "metric_area_safe": False, "polar_cutoff": MERCATOR_MAX_LAT},
    "EPSG:4269": {"name": "NAD83 Geographic", "units": "degree", "axis_order_trap": True, "metric_area_safe": False},
    "EPSG:6933": {"name": "WGS 84 / NSIDC EASE-Grid 2.0 Global", "units": "metre", "axis_order_trap": False, "metric_area_safe": True},
}


def haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in metres on a spherical Earth (R=6,371,008.8 m)."""
    r = 6_371_008.8
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlmb = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlmb / 2.0) ** 2
    return 2.0 * r * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def lonlat_to_mercator_m(lon: float, lat: float) -> tuple[float, float]:
    clamped = max(-MERCATOR_MAX_LAT, min(MERCATOR_MAX_LAT, lat))
    x = EARTH_RADIUS_M * math.radians(lon)
    y = EARTH_RADIUS_M * math.log(math.tan(math.pi / 4.0 + math.radians(clamped) / 2.0))
    return round(x, 3), round(y, 3)


def lonlat_to_tile_xyz(lon: float, lat: float, zoom: int) -> tuple[int, int, int]:
    if not (0 <= zoom <= 22):
        raise ValueError(f"Zoom must be in [0, 22], got {zoom}")
    clamped = max(-MERCATOR_MAX_LAT, min(MERCATOR_MAX_LAT, lat))
    n = 1 << zoom
    x = int(max(0, min(n - 1, math.floor((lon + 180.0) / 360.0 * n))))
    lat_rad = math.radians(clamped)
    y = int(max(0, min(n - 1, math.floor((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n))))
    return zoom, x, y


def audit_crs_safety(
    source_crs: str,
    target_crs: str,
    *,
    operation_kind: str = "visualization",
    bbox: tuple[float, float, float, float] | None = None,
    source_label: str = "<crs_audit>",
) -> dict[str, Any]:
    """Evaluate CRS transformation safety (polar limits, Mercator distortion, axis-order traps)."""
    src = source_crs.upper().strip()
    dst = target_crs.upper().strip()
    warnings: list[str] = []
    errors: list[str] = []

    if src not in KNOWN_CRS and not src.startswith("EPSG:326") and not src.startswith("EPSG:327"):
        warnings.append(f"Unrecognized source CRS {src}; verify datum explicitly.")
    if dst not in KNOWN_CRS and not dst.startswith("EPSG:326") and not dst.startswith("EPSG:327"):
        warnings.append(f"Unrecognized target CRS {dst}; verify datum explicitly.")

    if dst == "EPSG:3857" and operation_kind in ("area", "buffer", "geodesic_distance"):
        errors.append("Cannot compute metric area/buffer/geodesic distance directly in EPSG:3857 (Pseudo-Mercator scale distortion); project to equal-area or local UTM.")
    if src == "EPSG:4326" and operation_kind in ("area", "buffer"):
        errors.append("Cannot compute metric area/buffer in geographic degrees (EPSG:4326) without geodesic or projected transform.")

    if bbox is not None:
        w, s, e, n = bbox
        if not (-180.0 <= w <= 180.0 and -180.0 <= e <= 180.0 and -90.0 <= s <= 90.0 and -90.0 <= n <= 90.0):
            errors.append(f"Bounding box out of WGS84 range: {bbox}")
        if dst == "EPSG:3857" and (abs(s) > MERCATOR_MAX_LAT or abs(n) > MERCATOR_MAX_LAT):
            errors.append(f"Latitude exceeds Web Mercator ±{MERCATOR_MAX_LAT:.4f}° polar cutoff: s={s}, n={n}")

    if KNOWN_CRS.get(src, {}).get("axis_order_trap") or KNOWN_CRS.get(dst, {}).get("axis_order_trap"):
        warnings.append("EPSG:4326/4269 uses (lat, lon) in strict OGC/PROJ definitions vs (lon, lat) in GeoJSON/CRS:84; pin always_xy=True.")

    safe = len(errors) == 0
    facets = {
        "crs_safety": make_facet(
            "crs_safety",
            {
                "safe": safe,
                "source_crs": src,
                "target_crs": dst,
                "operation_kind": operation_kind,
                "errors": errors,
                "warnings": warnings,
            },
            coverage=CoverageDeclaration.complete("crs"),
            item_count=len(errors) + len(warnings),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="crs_audit",
        facets=facets,
        signatures=[make_signature("crs_gate", "pass" if safe else "blocked", {"src": src, "dst": dst})],
        source_mode="derived",
    )
