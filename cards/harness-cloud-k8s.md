---
schema: "harness_card/1"
name: "harness-cloud-k8s"
domain: "infra_and_cloud"
icm_form: "record_library"
version: "1.0.0"
cli: ".agents/skills/kubernetes-drift-guardian/scripts/k8s_cli.py"
capabilities: ["k8s_manifest_audit", "k8s_rbac_audit", "live_drift_diff", "prometheus_slo_check", "sarif_export"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1", "sarif/2.1.0", "envelope/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider", "harness-security-forensics"]
delegates_to: ["harness-data-lakehouse", "harness-security-forensics"]
invariants: ["Read-Only Cluster Audit", "SARIF 2.1.0 Handshake"]
---

```ascii
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-cloud-k8s                                                                                                                             │
│ Category: infra_and_cloud                                                                                                                            │
│ Version: 1.0.0                                                                                                                                       │
│ Invocation: python .agents/skills/kubernetes-drift-guardian/scripts/k8s_cli.py                                                                       │
│ Triggers: "kubernetes", "k8s", "rbac", "drift", "prometheus", "containers", "cloud", "sarif"                                                         │
│ Requires: "json/any"                                                                                                                                 │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1", "sarif/2.1.0", "envelope/1"                                                               │
│ Target: Detect Kubernetes manifest drift, audit RBAC least-privilege posture, and verify container sandboxing controls using tracked record shelves. │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Cloud Infrastructure & Kubernetes Drift Guardian Harness (`harness-cloud-k8s`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Detect Kubernetes manifest drift, audit RBAC least-privilege posture, and verify container sandboxing controls using tracked record shelves.
- **Epistemic Stance:** Declarative desired-vs-live drift verification: separate observed manifest posture from unauthenticated cluster state.
- **ICM Form:** `record_library` | **Core Package:** `k8s_core`

### Use Cases

- **Use Case 1:** Audit Kubernetes manifests and RBAC bindings for policy drift and track remediation tickets in records/.
- **Use Case 2:** Verify container sandbox isolation and Prometheus metric exposition posture.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Parse Manifests** | Load desired and live Kubernetes YAML snapshots | `k8s_inventory` | YAML parsed safely without execution |
| **Stage 2: Audit RBAC & Sandbox** | Detect wildcard roles, privileged pods, and security context gaps | `audit_findings` | All policy findings classified by severity |
| **Stage 3: Diff Drift** | Compare desired vs live cluster state and Prometheus SLOs | `drift_report` | Drift delta itemized deterministically |
| **Stage 4: Export SARIF & KG** | Emit sarif/2.1.0 for security forensics and kg_triples/1 | `sarif/2.1.0` | SARIF 2.1.0 schema and bundle integrity verified |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/kubernetes-drift-guardian/scripts/k8s_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/k8s_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `audit-manifests` | `python .agents/skills/kubernetes-drift-guardian/scripts/k8s_cli.py audit-manifests` | Parse JSON/YAML manifests and audit RBAC & container sandbox controls. |
| `diff-drift` | `python .agents/skills/kubernetes-drift-guardian/scripts/k8s_cli.py diff-drift` | Compare desired Kubernetes manifests against a live snapshot. |
| `check-prometheus` | `python .agents/skills/kubernetes-drift-guardian/scripts/k8s_cli.py check-prometheus` | Validate Prometheus text exposition metrics offline. |
| `audit-resilience` | `python .agents/skills/kubernetes-drift-guardian/scripts/k8s_cli.py audit-resilience` | Audit Kubernetes Deployments, StatefulSets, and Ingresses for probes, replicas, timeouts & rate limits. |
| `check-golden-signals` | `python .agents/skills/kubernetes-drift-guardian/scripts/k8s_cli.py check-golden-signals` | Audit Prometheus metrics for SRE Four Golden Signals and P99 histogram bucket coverage. |
| `inspect-bundle` | `python .agents/skills/kubernetes-drift-guardian/scripts/k8s_cli.py inspect-bundle` | Inspect and verify a k8s_core.bundle/2 file. |
| `sarif-export` | `python .agents/skills/kubernetes-drift-guardian/scripts/k8s_cli.py sarif-export` | Export SARIF 2.1.0 findings for harness-security-forensics. |
| `kg-export` | `python .agents/skills/kubernetes-drift-guardian/scripts/k8s_cli.py kg-export` | Export k8s_core.kg_triples/1 triples for harness-knowledge-graph. |
| `run-pipeline` | `python .agents/skills/kubernetes-drift-guardian/scripts/k8s_cli.py run-pipeline` | Run the end-to-end Kubernetes drift & posture pipeline on a manifest. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`sarif/2.1.0`) | `harness-security-forensics` | sarif-export -> ingest-sarif: Forward Kubernetes RBAC/drift findings as SARIF 2.1.0 |
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Ingest infrastructure audit triples into property graph |
| `->PRECEDES` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Run formal .dialog policy queries over K8s posture triples |

## Anti-Patterns

- **Do NOT use for `offensive_exploitation`** — Refuse active exploitation or unauthenticated cluster mutation; delegate static security correlation to harness-security-forensics. (Delegate to `harness-security-forensics`)
- **Do NOT use for `marketing_analytics`** — BigQuery analytics and tabular attribution pipelines belong to harness-data-lakehouse. (Delegate to `harness-data-lakehouse`)

## Mandatory Invariants Checklist

- [ ] **Read-Only Cluster Audit**: Never mutate live clusters without explicit external operator approval.
- [ ] **SARIF 2.1.0 Handshake**: Always emit valid sarif/2.1.0 before snapping into harness-security-forensics.
