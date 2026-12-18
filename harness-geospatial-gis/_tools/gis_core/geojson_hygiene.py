"""RFC 7946 GeoJSON parser, OSINT GeoJSON consumer, and topology hygiene checker."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature, sha256_hex
from .io_guard import Budgets, TargetFailure, bounded_read_json


def _signed_ring_area_deg2(ring: list[list[float]]) -> float:
    area = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = float(ring[i][0]), float(ring[i][1])
        x2, y2 = float(ring[i + 1][0]), float(ring[i + 1][1])
        area += x1 * y2 - x2 * y1
    return 0.5 * area


def _approx_ring_area_m2(ring: list[list[float]]) -> float:
    if len(ring) < 4:
        return 0.0
    mean_lat = sum(float(pt[1]) for pt in ring[:-1]) / max(1, len(ring) - 1)
    m_per_deg_lat = 111_132.92
    m_per_deg_lon = 111_412.84 * max(0.01, math.cos(math.radians(mean_lat)))
    area = 0.0
    for i in range(len(ring) - 1):
        x1, y1 = float(ring[i][0]) * m_per_deg_lon, float(ring[i][1]) * m_per_deg_lat
        x2, y2 = float(ring[i + 1][0]) * m_per_deg_lon, float(ring[i + 1][1]) * m_per_deg_lat
        area += x1 * y2 - x2 * y1
    return abs(0.5 * area)


def _iter_coords(geom: dict[str, Any]) -> list[tuple[float, float]]:
    gtype = geom.get("type")
    coords = geom.get("coordinates")
    out: list[tuple[float, float]] = []
    if gtype == "Point" and isinstance(coords, (list, tuple)) and len(coords) >= 2:
        out.append((float(coords[0]), float(coords[1])))
    elif gtype in ("MultiPoint", "LineString") and isinstance(coords, list):
        for c in coords:
            if isinstance(c, (list, tuple)) and len(c) >= 2:
                out.append((float(c[0]), float(c[1])))
    elif gtype in ("MultiLineString", "Polygon") and isinstance(coords, list):
        for part in coords:
            for c in part:
                if isinstance(c, (list, tuple)) and len(c) >= 2:
                    out.append((float(c[0]), float(c[1])))
    elif gtype == "MultiPolygon" and isinstance(coords, list):
        for poly in coords:
            for ring in poly:
                for c in ring:
                    if isinstance(c, (list, tuple)) and len(c) >= 2:
                        out.append((float(c[0]), float(c[1])))
    elif gtype == "GeometryCollection":
        for sub in geom.get("geometries") or []:
            if isinstance(sub, dict):
                out.extend(_iter_coords(sub))
    return out


def audit_geojson_payload(
    payload: dict[str, Any],
    *,
    sliver_threshold_m2: float = 0.05,
    source_label: str = "<geojson>",
    budgets: Budgets | None = None,
) -> dict[str, Any]:
    """Validate RFC 7946 GeoJSON (including osint_core geojson-export) and detect topology defects."""
    b = budgets or Budgets()
    if not isinstance(payload, dict) or "type" not in payload:
        raise TargetFailure("malformed", "Payload is not valid GeoJSON", operation="audit_geojson_payload", path=source_label, format="geojson")

    ptype = payload["type"]
    if ptype == "FeatureCollection":
        raw_features = list(payload.get("features") or [])
    elif ptype == "Feature":
        raw_features = [payload]
    else:
        raw_features = [{"type": "Feature", "geometry": payload, "properties": {}}]

    omitted = 0
    if len(raw_features) > b.max_features:
        omitted = len(raw_features) - b.max_features
        raw_features = raw_features[: b.max_features]

    defects: list[dict[str, Any]] = []
    if not raw_features:
        defects.append({"feature_index": None, "kind": "empty_collection", "message": "GeoJSON contains zero features"})
    all_lons: list[float] = []
    all_lats: list[float] = []
    geom_counts: dict[str, int] = {}
    valid_features: list[dict[str, Any]] = []

    for idx, feat in enumerate(raw_features):
        geom = feat.get("geometry") if isinstance(feat, dict) else None
        if not isinstance(geom, dict) or not geom.get("type"):
            defects.append({"feature_index": idx, "kind": "missing_geometry", "message": "Feature missing geometry object"})
            continue
        gtype = str(geom["type"])
        geom_counts[gtype] = geom_counts.get(gtype, 0) + 1
        pts = _iter_coords(geom)
        bad_coord = False
        for lon, lat in pts:
            if not (math.isfinite(lon) and math.isfinite(lat) and -180.0 <= lon <= 180.0 and -90.0 <= lat <= 90.0):
                defects.append({"feature_index": idx, "kind": "invalid_coordinate", "message": f"Out-of-range WGS84 coordinate ({lon}, {lat})"})
                bad_coord = True
                break
            all_lons.append(lon)
            all_lats.append(lat)
        if bad_coord:
            continue

        if gtype in ("Polygon", "MultiPolygon"):
            polys = [geom.get("coordinates") or []] if gtype == "Polygon" else (geom.get("coordinates") or [])
            for poly in polys:
                for r_idx, ring in enumerate(poly):
                    if len(ring) < 4:
                        defects.append({"feature_index": idx, "kind": "degenerate_ring", "message": "Polygon ring has fewer than 4 positions"})
                        continue
                    if ring[0][:2] != ring[-1][:2]:
                        defects.append({"feature_index": idx, "kind": "unclosed_ring", "message": "Polygon ring first and last coordinates differ"})
                    signed = _signed_ring_area_deg2(ring)
                    if r_idx == 0 and signed < 0:
                        defects.append({"feature_index": idx, "kind": "winding_order", "message": "Exterior ring is clockwise (violates RFC 7946 CCW right-hand rule)"})
                    if r_idx == 0 and _approx_ring_area_m2(ring) < sliver_threshold_m2:
                        defects.append({"feature_index": idx, "kind": "sliver_polygon", "message": f"Polygon area below sliver threshold {sliver_threshold_m2} m²"})
        valid_features.append(feat)

    bbox = [min(all_lons), min(all_lats), max(all_lons), max(all_lats)] if all_lons else None
    cov = CoverageDeclaration.partial(omitted_count=omitted, scope="geojson") if omitted else CoverageDeclaration.complete("geojson")
    facets = {
        "geojson_hygiene": make_facet(
            "geojson_hygiene",
            {
                "valid": len(defects) == 0,
                "bundle_id": payload.get("bundle_id"),
                "feature_count": len(raw_features),
                "valid_feature_count": len(valid_features),
                "geometry_types": geom_counts,
                "bbox": bbox,
                "defect_count": len(defects),
                "defects": defects,
            },
            coverage=cov,
            item_count=len(raw_features),
        ),
        "normalized_features": make_facet(
            "normalized_features",
            {"type": "FeatureCollection", "features": valid_features},
            coverage=cov,
            item_count=len(valid_features),
        ),
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="geojson",
        facets=facets,
        signatures=[make_signature("geojson_hygiene", "clean" if not defects else "defects_found", {"features": len(raw_features), "defects": len(defects)})],
        source_mode="offline_capture",
        sha256=sha256_hex(json.dumps(payload, sort_keys=True, default=str)),
    )


def audit_geojson_file(path: str | Path, *, sliver_threshold_m2: float = 0.05, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    data = bounded_read_json(path, b.max_bytes, operation="audit_geojson_file")
    return audit_geojson_payload(data, sliver_threshold_m2=sliver_threshold_m2, source_label=str(path), budgets=b)
