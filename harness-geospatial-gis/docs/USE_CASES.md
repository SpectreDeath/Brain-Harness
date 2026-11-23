# Worked Use Cases: `harness-geospatial-gis`

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [Runbook](RUNBOOK.md)

## Scenario 1

- **Trigger / Input:** Route GIS workloads deterministically across open-source spatial engines and enforce CRS transformation safety gates.
- **Command / Stage Sequence:** Inspect [../CONTEXT.md](../CONTEXT.md), execute step workflow under `system_map`, and record structured outputs on disk.
- **Expected Artifact:** Verified output artifact in the harness workspace folder matching ICM shelf/stage schema.
- **Pass/Fail Check:** `harness icm audit .`, `harness icm links .`, and `harness dock run harness-geospatial-gis audit-docs` pass with zero errors.

## Scenario 2

- **Trigger / Input:** Audit geospatial disaster tile simulations and offline God's Eye View telemetry adapters cleanly.
- **Command / Stage Sequence:** Inspect [../CONTEXT.md](../CONTEXT.md), execute step workflow under `system_map`, and record structured outputs on disk.
- **Expected Artifact:** Verified output artifact in the harness workspace folder matching ICM shelf/stage schema.
- **Pass/Fail Check:** `harness icm audit .`, `harness icm links .`, and `harness dock run harness-geospatial-gis audit-docs` pass with zero errors.

## Scenario 3: Cold-Agent & Drift Verification

- **Trigger / Input:** Cold agent or scheduled governance audit on the materialized directory.
- **Command / Stage Sequence:** Read [../AGENTS.md](../AGENTS.md) and [../CONTEXT.md](../CONTEXT.md), then run `harness dock run harness-geospatial-gis validate`, `harness dock run harness-geospatial-gis audit-docs`, and `harness spawn check-drift .`.
- **Expected Artifact:** `DOCK_HARNESS_OK`, `DOCS_AUDIT_OK`, and JSON drift report with `drifted: false`.
- **Pass/Fail Check:** Exit code 0 across all validation commands.
