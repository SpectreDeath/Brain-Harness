"""Offline elevation flood-inundation, Web Mercator tile snapping & seismic fragility simulation."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from .crs_guard import EARTH_RADIUS_M, lonlat_to_tile_xyz
from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature
from .io_guard import Budgets, TargetFailure, bounded_read_json

DEFAULT_FRAGILITY_CURVE: tuple[tuple[float, float], ...] = (
    (6.5, 0.0),
    (7.0, 0.004),
    (8.0, 0.025),
    (9.0, 0.08),
    (10.0, 0.22),
)


def interpolate_collapse_prob(mmi: float, curve: tuple[tuple[float, float], ...] = DEFAULT_FRAGILITY_CURVE) -> float:
    if mmi <= curve[0][0]:
        return curve[0][1]
    if mmi >= curve[-1][0]:
        return curve[-1][1]
    for i in range(len(curve) - 1):
        x0, y0 = curve[i]
        x1, y1 = curve[i + 1]
        if x0 <= mmi <= x1:
            t = (mmi - x0) / (x1 - x0)
            return round(y0 + t * (y1 - y0), 6)
    return curve[-1][1]


def simulate_hazard_grid(
    spec: dict[str, Any],
    *,
    source_label: str = "<hazard_sim>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Run deterministic offline inundation + Mercator tile cell-scale + seismic fragility audit."""
    b = budgets or Budgets()
    grid = spec.get("elevation_grid_m") or []
    water_level_m = float(spec.get("water_level_m", 0.0))
    zoom = int(spec.get("zoom", 14))
    center_lat = float(spec.get("center_lat", 0.0))
    center_lon = float(spec.get("center_lon", 0.0))
    mmi = float(spec.get("seismic_mmi", 6.5))

    if not isinstance(grid, list) or not grid or not isinstance(grid[0], list):
        raise TargetFailure("malformed", "elevation_grid_m must be a non-empty 2D matrix", operation="simulate_hazard_grid", path=source_label)

    rows = len(grid)
    cols = len(grid[0])
    if rows * cols > b.max_grid_cells:
        raise TargetFailure("truncated", f"Grid cells {rows * cols} exceed budget {b.max_grid_cells}", operation="simulate_hazard_grid", path=source_label)

    inundated = 0
    max_depth = 0.0
    total_depth = 0.0
    for r in grid:
        for val in r:
            elev = float(val)
            depth = max(0.0, water_level_m - elev)
            if depth > 0.0:
                inundated += 1
                total_depth += depth
                if depth > max_depth:
                    max_depth = depth

    total_cells = rows * cols
    z, tx, ty = lonlat_to_tile_xyz(center_lon, center_lat, zoom)
    cell_m = (2.0 * math.pi * EARTH_RADIUS_M * math.cos(math.radians(center_lat))) / ((1 << zoom) * 256.0)
    collapse_prob = interpolate_collapse_prob(mmi)

    facets = {
        "hazard_simulation": make_facet(
            "hazard_simulation",
            {
                "grid_shape": [rows, cols],
                "total_cells": total_cells,
                "water_level_m": water_level_m,
                "inundated_cells": inundated,
                "inundated_fraction": round(inundated / total_cells, 4),
                "max_depth_m": round(max_depth, 3),
                "mean_inundated_depth_m": round(total_depth / inundated, 3) if inundated else 0.0,
                "tile_anchor": {"z": z, "x": tx, "y": ty, "pixel_scale_m": round(cell_m, 3)},
                "seismic_mmi": mmi,
                "collapse_probability": collapse_prob,
            },
            coverage=CoverageDeclaration.complete("hazard"),
            item_count=total_cells,
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="hazard_simulation",
        facets=facets,
        signatures=[make_signature("hazard_sim", f"z{z}_{tx}_{ty}", {"inundated_cells": inundated})],
        source_mode="simulation",
    )


def simulate_hazard_file(path: str | Path, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    spec = bounded_read_json(path, b.max_bytes, operation="simulate_hazard_file")
    return simulate_hazard_grid(spec, source_label=str(path), budgets=b)
