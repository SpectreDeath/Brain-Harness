# Architecture & Invariants: `harness-cloud-k8s`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-cloud-k8s` separates **ICM finding-record governance & cloud skills** from **pure-stdlib Kubernetes JSON/YAML manifest parsing, RBAC/sandbox auditing, drift diffing, and Prometheus exposition checks** through `_tools/k8s_core/`:

1. **Skill CLI Adapter (`.agents/skills/kubernetes-drift-guardian/scripts/k8s_cli.py`)** — Thin `click` wrapper handling flags, UTF-8 Windows streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and byte-budgeted delivery.
2. **Core Cloud & K8s Seam (`_tools/k8s_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**:
   - **Layer 0 (Foundation):** `io_guard.py` & `envelope.py` (`k8s_core.envelope/1`, `ev:<sha256>`, 3-valued facets).
   - **Layer 1 (Parsing & Posture):** `manifest_parser.py` (JSON & multi-document `---` YAML manifest parser), `rbac_audit.py` (RBAC wildcard/`cluster-admin`/escalation checks + container `privileged`/`hostPath`/`runAsNonRoot`/capabilities/resource-limits checks).
   - **Layer 2 (Drift & Observability):** `drift_diff.py` (recursive desired-vs-live drift diff ignoring cluster runtime metadata + Prometheus text exposition validator).
   - **Layer 3–4 (Bundles & Pipeline):** `k8s_bundle.py` (`k8s_core.bundle/2`, SARIF 2.1.0 export for `harness-security-forensics`, `k8s_core.kg_triples/1` for `harness-knowledge-graph`, ICM `records/` cards), `pipeline.py` (`run_k8s_pipeline`).
