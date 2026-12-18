---
schema: "harness_card/1"
name: "harness-geospatial-gis"
domain: "geospatial_and_osint"
icm_form: "system_map"
version: "1.0.0"
cli: ".agents/skills/open-source-gis-architect/scripts/gis_cli.py"
capabilities: ["geojson_validation", "crs_projection_audit", "gis_engine_routing", "hazard_simulation", "telemetry_spatial_resolution"]
requires_ports: ["geojson/1", "json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1", "geojson/1", "envelope/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-cloud-k8s", "harness-reverse-engineering"]
invariants: ["Open-Source Only & Passive", "Coordinate Sanity"]
---

```ascii
┌───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-geospatial-gis                                                                                                                                             │
│ Category: geospatial_and_osint                                                                                                                                            │
│ Version: 1.0.0                                                                                                                                                            │
│ Invocation: python .agents/skills/open-source-gis-architect/scripts/gis_cli.py                                                                                            │
│ Triggers: "gis", "geojson", "geospatial", "crs", "epsg", "haversine", "coordinates", "spatial"                                                                            │
│ Requires: "geojson/1", "json/any"                                                                                                                                         │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1", "geojson/1", "envelope/1"                                                                                      │
│ Target: Route spatial workloads across 14 open-source GIS engines with CRS projection safety gates, Mercator hazard simulations, and God's Eye View telemetry resolution. │
└───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Open-Source GIS, Spatial Simulation & Planetary OSINT Harness (`harness-geospatial-gis`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Route spatial workloads across 14 open-source GIS engines with CRS projection safety gates, Mercator hazard simulations, and God's Eye View telemetry resolution.
- **Epistemic Stance:** CRS-strict spatial integrity: validate projection EPSG codes and WGS84 coordinate bounds before distance, hazard, or engine routing calculations.
- **ICM Form:** `system_map` | **Core Package:** `gis_core`

### Use Cases

- **Use Case 1:** Route GIS workloads deterministically across open-source spatial engines and enforce CRS transformation safety gates.
- **Use Case 2:** Audit geospatial disaster tile simulations and offline God's Eye View telemetry adapters cleanly.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Ingest Spatial Input** | Consume geojson/1 FeatureCollection or spatial telemetry | `spatial_inventory` | Valid RFC 7946 geometry and coordinate ranges |
| **Stage 2: CRS Safety Gate** | Verify EPSG codes, datums, and Web Mercator distortion bounds | `crs_verdict` | No unsafe unit/projection mixing |
| **Stage 3: Analyze & Route** | Select open-source GIS engine and compute Haversine/hazard layers | `spatial_analysis` | Engine choice and metrics grounded |
| **Stage 4: Export GeoJSON & KG** | Emit geojson/1, pipeline_report/1, and kg_triples/1 | `geojson/1` | Features and spatial KG triples sealed |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/open-source-gis-architect/scripts/gis_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/gis_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `audit-geojson` | `python .agents/skills/open-source-gis-architect/scripts/gis_cli.py audit-geojson` | Validate RFC 7946 GeoJSON (including osint_core geojson-export) and detect ring/coordinate defects. |
| `check-crs` | `python .agents/skills/open-source-gis-architect/scripts/gis_cli.py check-crs` | Evaluate CRS transformation safety (Mercator distortion, polar cutoff, axis-order traps). |
| `route-engine` | `python .agents/skills/open-source-gis-architect/scripts/gis_cli.py route-engine` | Route a spatial workload deterministically across the 14-engine GIS catalog. |
| `simulate-hazard` | `python .agents/skills/open-source-gis-architect/scripts/gis_cli.py simulate-hazard` | Run offline flood inundation, Web Mercator tile snapping & seismic fragility check. |
| `analyze-telemetry` | `python .agents/skills/open-source-gis-architect/scripts/gis_cli.py analyze-telemetry` | Analyze offline GEV spatial telemetry JSONL captures. |
| `inspect-bundle` | `python .agents/skills/open-source-gis-architect/scripts/gis_cli.py inspect-bundle` | Inspect and verify a gis_core.bundle/2 file. |
| `kg-export` | `python .agents/skills/open-source-gis-architect/scripts/gis_cli.py kg-export` | Export gis_core.kg_triples/1 triples from a gis_core bundle or envelope. |
| `run-pipeline` | `python .agents/skills/open-source-gis-architect/scripts/gis_cli.py run-pipeline` | Run the end-to-end geospatial GIS pipeline on a manifest. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse spatial GeoJSON entities with external triples |
| `->PRECEDES` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Run formal topological/temporal spatial checks |
| `<-FEEDS` (`geojson/1`) | `harness-osint` | Artifact contains EXIF GPS coordinates |

## Anti-Patterns

- **Do NOT use for `binary_disassembly`** — Binary reverse engineering belongs to harness-reverse-engineering. (Delegate to `harness-reverse-engineering`)
- **Do NOT use for `k8s_rbac_audit`** — Kubernetes manifest auditing belongs to harness-cloud-k8s. (Delegate to `harness-cloud-k8s`)

## Mandatory Invariants Checklist

- [ ] **Open-Source Only & Passive**: Reject unauthorized live target tracking and proprietary vendor lock-in.
- [ ] **Coordinate Sanity**: Reject out-of-range lat/lon values and unvalidated CRS reprojections.
