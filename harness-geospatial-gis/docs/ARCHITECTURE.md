# Architecture & Invariants: `harness-geospatial-gis`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-geospatial-gis` separates **ICM system-map governance & GIS skills** from **pure-stdlib CRS validation, GeoJSON hygiene, engine routing, hazard math, and offline telemetry** through `_tools/gis_core/`:

1. **Skill CLI Adapter (`.agents/skills/open-source-gis-architect/scripts/gis_cli.py`)** — Thin `click` wrapper handling flags, UTF-8 Windows streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and byte-budgeted delivery.
2. **Core Geospatial Seam (`_tools/gis_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**:
   - **Layer 0 (Foundation):** `io_guard.py` (bounded reads, path sanitization, token redaction), `envelope.py` (`gis_core.envelope/1`, `ev:<sha256>`, 3-valued facets).
   - **Layer 1 (CRS, Topology & Routing):** `crs_guard.py` (WGS84/Web Mercator bounds, polar cutoff `±85.051129°`, geodesic Haversine distance, axis-order warnings), `geojson_hygiene.py` (RFC 7946 `FeatureCollection` consumer compatible with `harness-osint` `geojson-export`, winding-order/unclosed/sliver checks), `engine_router.py` (14-engine deterministic scorer + FalconView/kinetic sector guard).
   - **Layer 2 (Simulation & Offline Telemetry):** `hazard_sim.py` (offline elevation inundation grid, Mercator pixel scale, piecewise seismic fragility), `gev_telemetry.py` (offline ADS-B/AIS JSONL ingestion, critical-infra proximity hypotheses flagged `inferred: true`, pinhole camera ray math).
   - **Layer 3–4 (Bundles & Pipeline):** `gis_bundle.py` (`gis_core.bundle/2`, `gis_core.kg_triples/1` export for `harness-knowledge-graph`), `pipeline.py` (`run_gis_pipeline`).

## 2. Hard Safety & Epistemic Invariants

| Guardrail | Enforcement Mechanism |
|---|---|
| **CRS & Projection Safety** | Metric area/buffer calculations in `EPSG:4326` or `EPSG:3857` are explicitly flagged as unsafe; Web Mercator polar limits (`±85.0511°`) and axis-order traps are enforced. |
| **Restricted Sector Refusal** | `route_gis_workload` refuses `military` / `defense` / `kinetic` / `weapons_targeting` workloads with `TargetFailure("access", ...)`. |
| **Source vs. Inference Boundary** | Proximity alerts (`track:* near_infrastructure site:*`) carry explicit `inferred: true` flags and project distinctly into `gis_core.kg_triples/1`. |
