# CLI Reference: `harness-geospatial-gis`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/open-source-gis-architect/scripts/gis_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `audit-geojson <GEOJSON>` | Validate RFC 7946 GeoJSON (including `osint_core` `geojson-export`) for winding, unclosed rings, bounds, and slivers. |
| `check-crs --src EPSG:4326 --dst EPSG:3857 --op <OP>` | Verify CRS transformation safety for visualization, area, buffer, or geodesic distance. |
| `route-engine <WORKLOAD_JSON>` | Deterministically rank the 14 open-source GIS engines and enforce civilian/non-kinetic sector boundaries. |
| `simulate-hazard <HAZARD_JSON>` | Compute offline elevation inundation, Web Mercator tile anchor, and seismic collapse probability. |
| `analyze-telemetry <JSONL>` | Parse offline ADS-B/AIS telemetry JSONL captures and flag proximity hypotheses. |
| `inspect-bundle <BUNDLE>` | Verify `bundle_id` and per-envelope `evidence_id` integrity on `gis_core.bundle/2`. |
| `kg-export <BUNDLE_OR_ENV>` | Export `gis_core.kg_triples/1` triples for `harness-knowledge-graph`. |
| `run-pipeline <MANIFEST>` | Execute full end-to-end GeoJSON, CRS, routing, hazard, telemetry, and bundle pipeline. |
