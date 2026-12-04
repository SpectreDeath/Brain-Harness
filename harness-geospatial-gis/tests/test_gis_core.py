"""Tests for pure-stdlib _tools/gis_core and gis_cli.py including OSINT GeoJSON consumption & KG export."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

HARNESS_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = HARNESS_ROOT / "_tools"
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

from gis_core import (
    TargetFailure,
    analyze_telemetry_jsonl,
    audit_crs_safety,
    audit_geojson_file,
    audit_geojson_payload,
    equirectangular_ray,
    export_knowledge_graph_triples,
    haversine_m,
    inspect_gis_bundle,
    lonlat_to_mercator_m,
    lonlat_to_tile_xyz,
    pack_gis_bundle,
    route_gis_workload,
    run_gis_pipeline,
    simulate_hazard_file,
)


def test_geojson_hygiene_valid_and_defects() -> None:
    ok_env = audit_geojson_file(HARNESS_ROOT / "fixtures" / "osint_geojson.json")
    hyg = ok_env["facets"]["geojson_hygiene"]["data"]
    assert hyg["valid"] is True
    assert hyg["feature_count"] == 2
    assert hyg["bundle_id"] == "osint:demo-exif-001"

    bad_payload = {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "geometry": {
                "type": "Polygon",
                "coordinates": [[[0.0, 0.0], [0.0, 0.0001], [0.0001, 0.0001], [0.0001, 0.0]]],
            },
            "properties": {},
        }],
    }
    bad_env = audit_geojson_payload(bad_payload)
    kinds = {d["kind"] for d in bad_env["facets"]["geojson_hygiene"]["data"]["defects"]}
    assert "unclosed_ring" in kinds
    assert "winding_order" in kinds


def test_crs_safety_gate_and_geodesic_math() -> None:
    unsafe = audit_crs_safety("EPSG:4326", "EPSG:3857", operation_kind="area", bbox=(-10.0, -89.0, 10.0, 89.0))
    data = unsafe["facets"]["crs_safety"]["data"]
    assert data["safe"] is False
    assert len(data["errors"]) >= 2

    dist = haversine_m(40.758, -73.9855, 40.7585, -73.9860)
    assert 50.0 < dist < 100.0
    mx, my = lonlat_to_mercator_m(-73.9855, 40.758)
    assert mx < 0 < my
    z, x, y = lonlat_to_tile_xyz(-73.9855, 40.758, 14)
    assert (z, x, y) == (14, 4824, 6157)


def test_engine_routing_and_restricted_sector_refusal() -> None:
    res = route_gis_workload({
        "geometry_type": "raster",
        "domain": "flood",
        "has_lidar": True,
        "sector": "civilian",
    })
    assert res["facets"]["engine_routing"]["data"]["catalog_count"] == 14
    with pytest.raises(TargetFailure) as exc_info:
        route_gis_workload({"sector": "military"})
    assert exc_info.value.failure_kind == "access"


def test_hazard_sim_telemetry_and_ray() -> None:
    haz = simulate_hazard_file(HARNESS_ROOT / "fixtures" / "hazard_grid.json")
    h_data = haz["facets"]["hazard_simulation"]["data"]
    assert h_data["inundated_cells"] == 5
    assert h_data["collapse_probability"] > 0.0

    tel = analyze_telemetry_jsonl(
        HARNESS_ROOT / "fixtures" / "telemetry.jsonl",
        infra_sites=[{"site_id": "pier-42", "lat": 40.7580, "lon": -73.9855}],
        proximity_threshold_m=1000.0,
    )
    assert tel["facets"]["telemetry_observations"]["data"]["track_count"] == 2
    assert tel["facets"]["proximity_hypotheses"]["data"]["alert_count"] == 1
    assert tel["facets"]["proximity_hypotheses"]["data"]["inferred"] is True

    ray = equirectangular_ray(yaw_deg=90.0, pitch_deg=10.0)
    assert ray["azimuth_deg"] == 90.0
    assert ray["elevation_deg"] == 10.0


def test_bundle_integrity_and_pipeline_cli() -> None:
    report = run_gis_pipeline(HARNESS_ROOT / "fixtures" / "gis_manifest.json")
    assert report["case_id"] == "GIS-DEMO-001"
    assert report["geojson_summary"]["valid"] is True
    assert report["crs_summary"]["safe"] is True
    assert report["kg_triples"]["schema"] == "gis_core.kg_triples/1"
    assert report["kg_triples_count"] >= 3

    info = inspect_gis_bundle(report["bundle"], verify=True)
    assert info["envelope_count"] == 5

    report["bundle"]["envelopes"][0]["artifact"]["path"] = "tampered.geojson"
    with pytest.raises(TargetFailure):
        inspect_gis_bundle(report["bundle"], verify=True)

    cli = HARNESS_ROOT / ".agents" / "skills" / "open-source-gis-architect" / "scripts" / "gis_cli.py"
    proc = subprocess.run(
        [sys.executable, str(cli), "run-pipeline", str(HARNESS_ROOT / "fixtures" / "gis_manifest.json"), "--detail", "summary"],
        cwd=str(HARNESS_ROOT),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["case_id"] == "GIS-DEMO-001"
