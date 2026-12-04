"""Pure-stdlib Geospatial GIS core seam for ``harness-geospatial-gis``."""

from .crs_guard import EARTH_RADIUS_M, MERCATOR_MAX_LAT, audit_crs_safety, haversine_m, lonlat_to_mercator_m, lonlat_to_tile_xyz
from .engine_router import ENGINE_CATALOG, route_gis_workload
from .envelope import ENVELOPE_SCHEMA, CoverageDeclaration, FacetAvailability, canonical_json, evidence_id, make_envelope, make_facet, sha256_hex
from .geojson_hygiene import audit_geojson_file, audit_geojson_payload
from .gev_telemetry import analyze_offline_telemetry, analyze_telemetry_jsonl, equirectangular_ray
from .gis_bundle import GIS_BUNDLE_SCHEMA, deliver_budgeted_result, export_knowledge_graph_triples, inspect_gis_bundle, pack_gis_bundle, verify_envelope_integrity
from .hazard_sim import interpolate_collapse_prob, simulate_hazard_file, simulate_hazard_grid
from .io_guard import Budgets, TargetFailure, configure_utf8_streams, emit_json, guarded, sanitize_path
from .pipeline import run_gis_pipeline

__all__ = [
    "Budgets",
    "CoverageDeclaration",
    "EARTH_RADIUS_M",
    "ENGINE_CATALOG",
    "ENVELOPE_SCHEMA",
    "FacetAvailability",
    "GIS_BUNDLE_SCHEMA",
    "MERCATOR_MAX_LAT",
    "TargetFailure",
    "analyze_offline_telemetry",
    "analyze_telemetry_jsonl",
    "audit_crs_safety",
    "audit_geojson_file",
    "audit_geojson_payload",
    "canonical_json",
    "configure_utf8_streams",
    "deliver_budgeted_result",
    "emit_json",
    "equirectangular_ray",
    "evidence_id",
    "export_knowledge_graph_triples",
    "guarded",
    "haversine_m",
    "inspect_gis_bundle",
    "interpolate_collapse_prob",
    "lonlat_to_mercator_m",
    "lonlat_to_tile_xyz",
    "make_envelope",
    "make_facet",
    "pack_gis_bundle",
    "route_gis_workload",
    "run_gis_pipeline",
    "sanitize_path",
    "sha256_hex",
    "simulate_hazard_file",
    "simulate_hazard_grid",
    "verify_envelope_integrity",
]
