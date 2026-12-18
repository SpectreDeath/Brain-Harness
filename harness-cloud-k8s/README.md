# Cloud Infrastructure & Kubernetes Drift Guardian Harness (`harness-cloud-k8s`)

## Mission

Detect Kubernetes manifest drift, audit RBAC least-privilege posture, and verify container sandboxing controls using tracked record shelves.

## Use Cases

- **Use Case 1:** Audit Kubernetes manifests and RBAC bindings for policy drift and track remediation tickets in records/.
- **Use Case 2:** Verify container sandbox isolation and Prometheus metric exposition posture.

## Out of Scope

- Do NOT use for Unauthenticated external cluster mutation or active network exploitation
- Do NOT use for Text stylometry or BigQuery marketing attribution workflows

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-cloud-k8s_8956f5dc` |
| Graph Source | `cluster_16_cloud_infrastructure_architect (cohesion=0.10, bridges=1)` |
| ICM Form | `record_library` |

## Quick Start

Run standalone CLI, doc verification, and tests from this harness directory:

```powershell
python .agents/skills/kubernetes-drift-guardian/scripts/k8s_cli.py run-pipeline fixtures/k8s_manifest.json --detail complete
python _tools/audit_docs.py
python -m pytest -q tests
```

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `cloud-infrastructure-architect` | [SKILL.md](.agents/skills/cloud-infrastructure-architect/SKILL.md) | [CARD.md](.agents/skills/cloud-infrastructure-architect/CARD.md) |
| `kubernetes-drift-guardian` | [SKILL.md](.agents/skills/kubernetes-drift-guardian/SKILL.md) | [CARD.md](.agents/skills/kubernetes-drift-guardian/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki_self_20261019_prometheus_exporter_01` | Zero-Dependency Prometheus Text Exposition Architecture and Observability Seams | `infrastructure_and_runtime/cloud` | `IMPORTED_UNVERIFIED` |
| `ki_hira_python_system_design_diagrams` | Diagram-as-Code for Cloud Architecture: Provider Node Hierarchies, Context Canvases, Fan-Out Grouping, Nested Clusters, and Typed Edge Protocols | `developer_experience/architecture` | `IMPORTED_UNVERIFIED` |
| `ki_self_20260922_01` | Subprocess Stderr Drainage, Ring Buffers, and Crash Visibility in Sandboxed Transports | `security_and_forensics/sandboxing` | `IMPORTED_UNVERIFIED` |
| `ki-shim-tiered-permission-and-symlink-sandbox` | Shim: 4-Tier Capability Permission Gating, Ancestor Symlink Sandbox & Bounded File/Shell Execution | `agent_orchestration` | `IMPORTED_UNVERIFIED` |
| `ki_20260821_06` | Verification Standard — Isolated Plugin Sandboxing | `security_and_forensics` | `IMPORTED_UNVERIFIED` |
| `ki_20260823_01` | Subprocess Sandbox Boundary & Dynamic Plugin Isolation | `security_and_forensics` | `IMPORTED_UNVERIFIED` |
