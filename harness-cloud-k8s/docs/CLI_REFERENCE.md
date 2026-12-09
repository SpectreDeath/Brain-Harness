# CLI Reference: `harness-cloud-k8s`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/kubernetes-drift-guardian/scripts/k8s_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `audit-manifests <FILE>` | Parse JSON or multi-document YAML manifests and audit RBAC & container sandbox controls. |
| `audit-resilience <FILE>` | Audit workloads and Ingresses for readiness/liveness probes, replica redundancy, rate limits & timeouts. |
| `diff-drift <DESIRED> <LIVE>` | Compare desired manifests against a live snapshot ignoring runtime cluster fields. |
| `check-prometheus <PROM_FILE>` | Validate Prometheus `# HELP`/`# TYPE` headers and metric sample lines offline. |
| `check-golden-signals <PROM_FILE>` | Verify SRE Four Golden Signals (latency, traffic, errors, saturation) & P99 `_bucket` histogram coverage. |
| `inspect-bundle <BUNDLE>` | Verify `bundle_id` and per-envelope `evidence_id` integrity on `k8s_core.bundle/2`. |
| `sarif-export <BUNDLE>` / `kg-export <BUNDLE>` | Export SARIF 2.1.0 (`harness-security-forensics`) or `k8s_core.kg_triples/1` (`harness-knowledge-graph`). |
| `run-pipeline <MANIFEST>` | Run end-to-end posture audit, drift diff, Prometheus validation, and bundle creation. |
