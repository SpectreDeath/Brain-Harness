"""End-to-end geospatial pipeline orchestration."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .crs_guard import audit_crs_safety
from .engine_router import route_gis_workload
from .geojson_hygiene import audit_geojson_file
from .gev_telemetry import analyze_telemetry_jsonl
from .gis_bundle import export_knowledge_graph_triples, pack_gis_bundle
from .hazard_sim import simulate_hazard_file
from .io_guard import Budgets, TargetFailure, bounded_read_json


def run_gis_pipeline(manifest_path: str | Path, *, budgets: Budgets | None = None) -> dict[str, Any]:
    b = budgets or Budgets()
    mp = Path(manifest_path)
    manifest = bounded_read_json(mp, b.max_bytes, operation="run_gis_pipeline")
    if not isinstance(manifest, dict):
        raise TargetFailure("malformed", "Manifest must be a JSON object", operation="run_gis_pipeline", path=mp)

    base = mp.parent
    case_id = str(manifest.get("case_id") or "").strip()
    if not case_id:
        raise TargetFailure("selection", "Manifest missing required case_id", operation="run_pipeline")
    if not any(manifest.get(k) for k in ("geojson_source", "source_crs", "workload_profile", "hazard_spec", "telemetry_jsonl")):
        raise TargetFailure("selection", "Manifest must declare at least one geospatial input or CRS transform", operation="run_gis_pipeline", path=mp)
    envelopes: list[dict[str, Any]] = []

    geojson_summary: dict[str, Any] = {}
    bbox_tuple: tuple[float, float, float, float] | None = None
    if manifest.get("geojson_source"):
        gj_env = audit_geojson_file(base / str(manifest["geojson_source"]), budgets=b)
        geojson_summary = gj_env["facets"]["geojson_hygiene"]["data"]
        if geojson_summary.get("bbox") and len(geojson_summary["bbox"]) == 4:
            bx = geojson_summary["bbox"]
            bbox_tuple = (float(bx[0]), float(bx[1]), float(bx[2]), float(bx[3]))
        envelopes.append(gj_env)

    crs_env = audit_crs_safety(
        str(manifest.get("source_crs") or "EPSG:4326"),
        str(manifest.get("target_crs") or "EPSG:3857"),
        operation_kind=str(manifest.get("operation_kind") or "visualization"),
        bbox=bbox_tuple,
        source_label=f"{case_id}:crs",
    )
    envelopes.append(crs_env)

    routing_summary: dict[str, Any] = {}
    if manifest.get("workload_profile"):
        r_env = route_gis_workload(manifest["workload_profile"], source_label=f"{case_id}:routing")
        routing_summary = r_env["facets"]["engine_routing"]["data"]
        envelopes.append(r_env)

    hazard_summary: dict[str, Any] = {}
    if manifest.get("hazard_spec"):
        h_env = simulate_hazard_file(base / str(manifest["hazard_spec"]), budgets=b)
        hazard_summary = h_env["facets"]["hazard_simulation"]["data"]
        envelopes.append(h_env)

    telemetry_summary: dict[str, Any] = {}
    if manifest.get("telemetry_jsonl"):
        sites = manifest.get("infra_sites") or []
        t_env = analyze_telemetry_jsonl(
            base / str(manifest["telemetry_jsonl"]),
            infra_sites=sites,
            proximity_threshold_m=float(manifest.get("proximity_threshold_m", 5_000.0)),
            budgets=b,
        )
        telemetry_summary = {
            **t_env["facets"]["telemetry_observations"]["data"],
            "proximity_alerts": t_env["facets"]["proximity_hypotheses"]["data"]["alert_count"],
        }
        envelopes.append(t_env)

    bundle = pack_gis_bundle(envelopes, case_id=case_id, notes=str(manifest.get("notes") or ""))
    kg_triples = export_knowledge_graph_triples(bundle)

    return {
        "schema": "gis_core.pipeline_report/1",
        "case_id": case_id,
        "bundle_id": bundle["bundle_id"],
        "envelope_count": bundle["envelope_count"],
        "geojson_summary": {k: v for k, v in geojson_summary.items() if k != "defects"},
        "crs_summary": crs_env["facets"]["crs_safety"]["data"],
        "routing_summary": {k: v for k, v in routing_summary.items() if k != "rankings"},
        "hazard_summary": hazard_summary,
        "telemetry_summary": {k: v for k, v in telemetry_summary.items() if k != "tracks"},
        "kg_triples_count": kg_triples["triple_count"],
        "kg_triples": kg_triples,
        "bundle": bundle,
    }
