# Worked Use Cases: `harness-cloud-k8s`

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [Runbook](RUNBOOK.md)

## Scenario 1

- **Trigger / Input:** Audit Kubernetes manifests and RBAC bindings for policy drift and track remediation tickets in records/.
- **Command / Stage Sequence:** Inspect [../CONTEXT.md](../CONTEXT.md), execute step workflow under `record_library`, and record structured outputs on disk.
- **Expected Artifact:** Verified output artifact in the harness workspace folder matching ICM shelf/stage schema.
- **Pass/Fail Check:** `harness icm audit .`, `harness icm links .`, and `harness dock run harness-cloud-k8s audit-docs` pass with zero errors.

## Scenario 2

- **Trigger / Input:** Verify container sandbox isolation and Prometheus metric exposition posture.
- **Command / Stage Sequence:** Inspect [../CONTEXT.md](../CONTEXT.md), execute step workflow under `record_library`, and record structured outputs on disk.
- **Expected Artifact:** Verified output artifact in the harness workspace folder matching ICM shelf/stage schema.
- **Pass/Fail Check:** `harness icm audit .`, `harness icm links .`, and `harness dock run harness-cloud-k8s audit-docs` pass with zero errors.

## Scenario 3: Cold-Agent & Drift Verification

- **Trigger / Input:** Cold agent or scheduled governance audit on the materialized directory.
- **Command / Stage Sequence:** Read [../AGENTS.md](../AGENTS.md) and [../CONTEXT.md](../CONTEXT.md), then run `harness dock run harness-cloud-k8s validate`, `harness dock run harness-cloud-k8s audit-docs`, and `harness spawn check-drift .`.
- **Expected Artifact:** `DOCK_HARNESS_OK`, `DOCS_AUDIT_OK`, and JSON drift report with `drifted: false`.
- **Pass/Fail Check:** Exit code 0 across all validation commands.
