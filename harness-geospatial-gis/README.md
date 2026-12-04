# Open-Source GIS, Spatial Simulation & Planetary OSINT Harness (`harness-geospatial-gis`)

## Mission

Route spatial workloads across 14 open-source GIS engines with CRS projection safety gates, Mercator hazard simulations, and God's Eye View telemetry resolution.

## Use Cases

- **Use Case 1:** Route GIS workloads deterministically across open-source spatial engines and enforce CRS transformation safety gates.
- **Use Case 2:** Audit geospatial disaster tile simulations and offline God's Eye View telemetry adapters cleanly.

## Out of Scope

- Do NOT use for Commercial Esri licensing procurement or kinetic/unauthorized target tracking
- Do NOT use for Binary reverse engineering or Kubernetes manifest auditing

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-geospatial-gis_f501390d` |
| Graph Source | `cluster_04_external_repo_bridge_forge (cohesion=0.10, bridges=19)` |
| ICM Form | `system_map` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-geospatial-gis validate
harness dock run harness-geospatial-gis audit-docs
harness dock run harness-geospatial-gis icm-audit
harness dock run harness-geospatial-gis icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `open-source-gis-architect` | [SKILL.md](.agents/skills/open-source-gis-architect/SKILL.md) | [CARD.md](.agents/skills/open-source-gis-architect/CARD.md) |
| `geospatial-disaster-simulation` | [SKILL.md](.agents/skills/geospatial-disaster-simulation/SKILL.md) | [CARD.md](.agents/skills/geospatial-disaster-simulation/CARD.md) |
| `gods-eye-view` | [SKILL.md](.agents/skills/gods-eye-view/SKILL.md) | [CARD.md](.agents/skills/gods-eye-view/CARD.md) |
| `crafting-skills` | [SKILL.md](.agents/skills/crafting-skills/SKILL.md) | [CARD.md](.agents/skills/crafting-skills/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki_oliinyk_geospatial_disaster_simulation` | Geospatial Disaster Simulation on Real Maps: Tile-Aligned Canvas Draping, Elevation Inundation, Three.js Shared WebGL Context, and Feature-State Building Collapse Physics | `scientific_computing/geospatial` | `VERIFIED` |
| `ki_20260908_earthengine_01` | Google Earth Engine Planetary Geospatial Processing & Domain Partitioning Architecture | `infrastructure_and_runtime` | `VERIFIED` |
| `ki_20260922_gis_geography_open_source` | Open-Source GIS Architecture & Multicriteria Software Benchmarking | `data_engineering` | `VERIFIED` |
| `ki_20261010_gev_offline_spatial_infrastructure_ingestion` | Offline Critical Infrastructure Multi-Source Spatial Indexing Engine | `scientific_computing/geospatial` | `VERIFIED` |
| `ki_20261010_gev_inverse_pinhole_reprojection` | Equirectangular Inverse-Sampling Pinhole Camera Reprojection Engine | `scientific_computing/geospatial` | `VERIFIED` |
| `ki_20261010_gev_downward_dependency_architecture` | Downward-Only Tool Boundary Architecture & Package Isolation Invariant | `scientific_computing/geospatial` | `VERIFIED` |
