"""Deterministic 14-engine open-source GIS workload router & FalconView domain guard."""

from __future__ import annotations

from typing import Any

from .envelope import CoverageDeclaration, make_envelope, make_facet, make_signature
from .io_guard import TargetFailure

RESTRICTED_SECTORS = frozenset({"military", "defense", "kinetic", "weapons_targeting"})

ENGINE_CATALOG: tuple[dict[str, Any], ...] = (
    {"id": "postgis", "name": "PostGIS", "roles": ("vector", "sql", "routing", "enterprise"), "scale_gb_min": 0.1},
    {"id": "duckdb_spatial", "name": "DuckDB Spatial", "roles": ("vector", "analytics", "parquet", "geoparquet"), "scale_gb_min": 0.01},
    {"id": "gdal_ogr", "name": "GDAL / OGR", "roles": ("etl", "raster", "vector", "reproject"), "scale_gb_min": 0.0},
    {"id": "qgis", "name": "QGIS", "roles": ("desktop", "cartography", "vector", "raster"), "scale_gb_min": 0.0},
    {"id": "tippecanoe", "name": "Tippecanoe", "roles": ("tiles", "mvt", "vector", "web_map"), "scale_gb_min": 0.05},
    {"id": "martin", "name": "Martin Tile Server", "roles": ("tiles", "mvt", "postgis", "serving"), "scale_gb_min": 0.0},
    {"id": "maplibre_gl", "name": "MapLibre GL JS", "roles": ("web_map", "visualization", "3d", "disaster"), "scale_gb_min": 0.0},
    {"id": "geoserver", "name": "GeoServer", "roles": ("ogc", "wms", "wfs", "serving"), "scale_gb_min": 0.0},
    {"id": "pdal", "name": "PDAL", "roles": ("lidar", "point_cloud", "elevation"), "scale_gb_min": 0.0},
    {"id": "grass_gis", "name": "GRASS GIS", "roles": ("hydrology", "terrain", "raster", "twi"), "scale_gb_min": 0.0},
    {"id": "saga_gis", "name": "SAGA GIS", "roles": ("terrain", "geomorphometry", "raster"), "scale_gb_min": 0.0},
    {"id": "whitebox_tools", "name": "WhiteboxTools", "roles": ("hydrology", "lidar", "dem", "flood"), "scale_gb_min": 0.0},
    {"id": "rasterio_shapely", "name": "Rasterio + Shapely", "roles": ("python", "raster", "vector", "pipeline"), "scale_gb_min": 0.0},
    {"id": "kepler_gl", "name": "Kepler.gl", "roles": ("telemetry", "time_series", "visualization"), "scale_gb_min": 0.0},
)


def route_gis_workload(profile: dict[str, Any], *, source_label: str = "<gis_workload>") -> dict[str, Any]:
    """Deterministically rank the 14 open-source GIS engines for a workload profile."""
    sector = str(profile.get("sector") or "civilian").lower().strip()
    if sector in RESTRICTED_SECTORS:
        raise TargetFailure(
            "access",
            f"Refused restricted/kinetic sector workload: {sector}",
            operation="route_gis_workload",
            path=source_label,
        )

    geom_type = str(profile.get("geometry_type") or "vector_polygon").lower()
    domain = str(profile.get("domain") or "general_gis").lower()
    formats = {str(f).lower() for f in (profile.get("data_formats") or [])}
    scale_gb = float(profile.get("scale_gb") or 0.0)
    has_lidar = bool(profile.get("has_lidar", False))
    has_ts = bool(profile.get("has_time_series", False))
    analysis = str(profile.get("analysis") or "").lower()

    scored: list[dict[str, Any]] = []
    for eng in ENGINE_CATALOG:
        roles = set(eng["roles"])
        score = 10
        reasons: list[str] = []
        if "vector" in geom_type and "vector" in roles:
            score += 20
            reasons.append("vector support")
        if "raster" in geom_type and "raster" in roles:
            score += 20
            reasons.append("raster support")
        if has_lidar and "lidar" in roles:
            score += 30
            reasons.append("LiDAR point cloud native")
        if has_ts and ("time_series" in roles or "telemetry" in roles):
            score += 25
            reasons.append("temporal telemetry support")
        if ("geoparquet" in formats or "parquet" in formats) and "geoparquet" in roles:
            score += 25
            reasons.append("GeoParquet columnar scan")
        if ("geojson" in formats or "shapefile" in formats) and "etl" in roles:
            score += 15
            reasons.append("broad vector format ETL")
        if analysis and analysis in roles:
            score += 25
            reasons.append(f"specialized for {analysis}")
        if any(k in domain for k in ("flood", "disaster", "hazard")) and ("flood" in roles or "disaster" in roles or "terrain" in roles):
            score += 22
            reasons.append("hazard/terrain simulation fit")
        if scale_gb >= 10.0 and eng["id"] in ("postgis", "duckdb_spatial", "tippecanoe", "pdal"):
            score += 15
            reasons.append("large-scale throughput")

        scored.append({"id": eng["id"], "name": eng["name"], "score": score, "reasons": reasons})

    scored.sort(key=lambda x: (-x["score"], x["id"]))
    top = scored[0]
    facets = {
        "engine_routing": make_facet(
            "engine_routing",
            {
                "recommended_engine": top["id"],
                "recommended_name": top["name"],
                "catalog_count": len(ENGINE_CATALOG),
                "rankings": scored[:5],
            },
            coverage=CoverageDeclaration.complete("routing"),
            item_count=len(scored),
        )
    }
    return make_envelope(
        target_path=source_label,
        detected_kind="gis_engine_routing",
        facets=facets,
        signatures=[make_signature("gis_router", top["id"], {"score": top["score"]})],
        source_mode="derived",
    )
