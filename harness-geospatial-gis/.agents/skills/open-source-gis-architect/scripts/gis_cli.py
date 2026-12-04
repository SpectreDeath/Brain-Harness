# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "click>=8.1.0",
# ]
# ///
"""Standalone Click CLI for GeoJSON hygiene, CRS safety gates, 14-engine GIS routing, hazard sim & GEV telemetry."""

from __future__ import annotations

from pathlib import Path
import sys

_HARNESS_ROOT = Path(__file__).resolve().parents[4]
_TOOLS = _HARNESS_ROOT / "_tools"
if _TOOLS.is_dir() and str(_TOOLS) not in sys.path:
    sys.path.insert(0, str(_TOOLS))

import click

from gis_core import (
    Budgets,
    analyze_telemetry_jsonl,
    audit_crs_safety,
    audit_geojson_file,
    configure_utf8_streams,
    deliver_budgeted_result,
    emit_json,
    export_knowledge_graph_triples,
    guarded,
    inspect_gis_bundle,
    route_gis_workload,
    run_gis_pipeline,
    simulate_hazard_file,
)
from gis_core.io_guard import bounded_read_json


@click.group(help="Geospatial GIS hygiene, CRS safety gate, 14-engine routing, hazard simulation & GEV telemetry.")
def cli() -> None:
    configure_utf8_streams()


@cli.command("audit-geojson")
@click.argument("geojson_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--sliver-threshold", type=float, default=0.05, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_audit_geojson(geojson_file: Path, sliver_threshold: float, output: Path | None) -> None:
    """Validate RFC 7946 GeoJSON (including osint_core geojson-export) and detect ring/coordinate defects."""
    emit_json(audit_geojson_file(geojson_file, sliver_threshold_m2=sliver_threshold, budgets=Budgets()), output)


@cli.command("check-crs")
@click.option("--src", default="EPSG:4326", show_default=True)
@click.option("--dst", default="EPSG:3857", show_default=True)
@click.option("--op", "operation_kind", default="visualization", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_check_crs(src: str, dst: str, operation_kind: str, output: Path | None) -> None:
    """Evaluate CRS transformation safety (Mercator distortion, polar cutoff, axis-order traps)."""
    emit_json(audit_crs_safety(src, dst, operation_kind=operation_kind), output)


@cli.command("route-engine")
@click.argument("workload_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_route_engine(workload_json: Path, output: Path | None) -> None:
    """Route a spatial workload deterministically across the 14-engine GIS catalog."""
    profile = bounded_read_json(workload_json, Budgets().max_bytes, operation="route_engine")
    emit_json(route_gis_workload(profile, source_label=str(workload_json)), output)


@cli.command("simulate-hazard")
@click.argument("hazard_json", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_simulate_hazard(hazard_json: Path, output: Path | None) -> None:
    """Run offline flood inundation, Web Mercator tile snapping & seismic fragility check."""
    emit_json(simulate_hazard_file(hazard_json, budgets=Budgets()), output)


@cli.command("analyze-telemetry")
@click.argument("telemetry_jsonl", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--proximity-m", type=float, default=5000.0, show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_analyze_telemetry(telemetry_jsonl: Path, proximity_m: float, output: Path | None) -> None:
    """Analyze offline GEV spatial telemetry JSONL captures."""
    emit_json(analyze_telemetry_jsonl(telemetry_jsonl, proximity_threshold_m=proximity_m, budgets=Budgets()), output)


@cli.command("inspect-bundle")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_inspect_bundle(bundle_file: Path, output: Path | None) -> None:
    """Inspect and verify a gis_core.bundle/2 file."""
    bundle = bounded_read_json(bundle_file, Budgets().max_bytes, operation="inspect_bundle")
    emit_json(inspect_gis_bundle(bundle, verify=True), output)


@cli.command("kg-export")
@click.argument("bundle_file", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_kg_export(bundle_file: Path, output: Path | None) -> None:
    """Export gis_core.kg_triples/1 triples from a gis_core bundle or envelope."""
    payload = bounded_read_json(bundle_file, Budgets().max_bytes, operation="kg_export")
    emit_json(export_knowledge_graph_triples(payload), output)


@cli.command("run-pipeline")
@click.argument("manifest", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option("--detail", type=click.Choice(["auto", "summary", "complete"]), default="summary", show_default=True)
@click.option("-o", "--output", type=click.Path(dir_okay=False, path_type=Path), default=None)
@guarded
def cmd_run_pipeline(manifest: Path, detail: str, output: Path | None) -> None:
    """Run the end-to-end geospatial GIS pipeline on a manifest."""
    report = run_gis_pipeline(manifest, budgets=Budgets())
    if detail == "summary":
        emit_json({k: v for k, v in report.items() if k not in ("bundle", "kg_triples")}, output)
    else:
        emit_json(deliver_budgeted_result(report, detail=detail), output)


if __name__ == "__main__":
    cli()
