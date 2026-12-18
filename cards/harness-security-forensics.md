---
schema: "harness_card/1"
name: "harness-security-forensics"
domain: "security_and_forensics"
icm_form: "record_library"
version: "1.0.0"
cli: ".agents/skills/mantis-security-review/scripts/sec_cli.py"
capabilities: ["sarif_ingestion", "commit_diff_sast", "ast_taint_scan", "passive_network_diagnostics", "subnet_analysis", "redteam_eval"]
requires_ports: ["sarif/2.1.0", "json/any"]
provides_ports: ["pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1", "sarif/2.1.0"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-reverse-engineering"]
invariants: ["SARIF Consumer Hub", "Passive Verification Only"]
---

```ascii
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-security-forensics                                                                                                                                                                    │
│ Category: security_and_forensics                                                                                                                                                                     │
│ Version: 1.0.0                                                                                                                                                                                       │
│ Invocation: python .agents/skills/mantis-security-review/scripts/sec_cli.py                                                                                                                          │
│ Triggers: "security", "forensics", "sarif", "taint", "ast", "diff", "redteam", "network"                                                                                                             │
│ Requires: "sarif/2.1.0", "json/any"                                                                                                                                                                  │
│ Provides: "pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1", "sarif/2.1.0"                                                                                                               │
│ Target: Execute commit-history security triage, SARIF 2.1.0 multi-provider correlation, AST/diff taint scanning, and passive network evidence verification tracked as auditable ICM finding records. │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Security Audit, Reverse Engineering & Forensics Harness (`harness-security-forensics`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Execute commit-history security triage, SARIF 2.1.0 multi-provider correlation, AST/diff taint scanning, and passive network evidence verification tracked as auditable ICM finding records.
- **Epistemic Stance:** Evidence-backed security correlation: ingest heterogeneous SARIF 2.1.0 findings from upstream harnesses, deduplicate patterns cleanly, and never speculate past observed taint/diff proof.
- **ICM Form:** `record_library` | **Core Package:** `sec_core`

### Use Cases

- **Use Case 1:** Run commit-history and AST taint triage on a target codebase, record structured findings in records/, rebuild records/_index.md via harness icm index, and stage verified lessons.
- **Use Case 2:** Cross-check multi-provider reverse-engineering evidence dossiers with explicit facet availability semantics and network fault isolation checks.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Ingest Security Inputs** | Consume upstream sarif/2.1.0, patches, or network snapshots | `normalized_findings` | Valid SARIF 2.1.0 or bounded capture schema |
| **Stage 2: AST & Diff Triage** | Scan Python AST sinks and commit diffs for security regressions | `triage_report` | Findings carry file/line/severity provenance |
| **Stage 3: Correlate & Redteam** | Evaluate adversarial suites and passive subnet telemetry | `forensic_verdict` | Correlated findings deduplicated cleanly |
| **Stage 4: Export SARIF & KG** | Emit sealed envelope/1, sarif/2.1.0, and kg_triples/1 | `kg_triples/1` | All security triples carry ev:<sha256> provenance |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/mantis-security-review/scripts/sec_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/sec_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `ingest-sarif` | `python .agents/skills/mantis-security-review/scripts/sec_cli.py ingest-sarif` | Ingest and normalize a SARIF 2.1.0 document (including re_core SARIF exports). |
| `scan-ast` | `python .agents/skills/mantis-security-review/scripts/sec_cli.py scan-ast` | Run zero-execution Python AST security taint & sink analysis. |
| `scan-resilience` | `python .agents/skills/mantis-security-review/scripts/sec_cli.py scan-resilience` | Audit Python source passively for missing HTTP timeouts, un-jittered retries & non-idempotent POST retries. |
| `triage-diff` | `python .agents/skills/mantis-security-review/scripts/sec_cli.py triage-diff` | Passively triage a unified diff/patch for boundary changes, secret leaks & unsafe flags. |
| `net-diagnose` | `python .agents/skills/mantis-security-review/scripts/sec_cli.py net-diagnose` | Run passive 7-layer network fault isolation against an offline capture snapshot. |
| `decode-flags` | `python .agents/skills/mantis-security-review/scripts/sec_cli.py decode-flags` | Decode hexadecimal or integer TCP flags offline. |
| `subnet-info` | `python .agents/skills/mantis-security-review/scripts/sec_cli.py subnet-info` | Describe IPv4 CIDR subnet geometry offline. |
| `eval-redteam` | `python .agents/skills/mantis-security-review/scripts/sec_cli.py eval-redteam` | Evaluate offline AI red-teaming containment transcripts. |
| `inspect-bundle` | `python .agents/skills/mantis-security-review/scripts/sec_cli.py inspect-bundle` | Inspect and verify SHA-256 integrity of a sec_core.bundle/2 file. |
| `sarif-export` | `python .agents/skills/mantis-security-review/scripts/sec_cli.py sarif-export` | Export merged SARIF 2.1.0 JSON from a sec_core bundle or envelope. |
| `kg-export` | `python .agents/skills/mantis-security-review/scripts/sec_cli.py kg-export` | Export sec_core.kg_triples/1 triples for harness-knowledge-graph. |
| `run-pipeline` | `python .agents/skills/mantis-security-review/scripts/sec_cli.py run-pipeline` | Run the end-to-end passive security forensics pipeline on a manifest. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Merge correlated SARIF and AST findings into fused KG |
| `->PRECEDES` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Evaluate security policy closures and PROV-O provenance |
| `<-FEEDS` (`sarif/2.1.0`) | `harness-cloud-k8s` | Forward Kubernetes RBAC/drift findings as SARIF 2.1.0 |
| `<-FEEDS` (`sarif/2.1.0`) | `harness-reverse-engineering` | Correlate static binary YARA/entropy findings via SARIF 2.1.0 |

## Anti-Patterns

- **Do NOT use for `offensive_exploitation`** — Refuse unauthorized offensive testing, active exploitation, or credential harvesting. (Hard Refusal)
- **Do NOT use for `binary_disassembly`** — Raw ELF/PE/APK/firmware binary dissection belongs upstream in harness-reverse-engineering (feeding SARIF into this harness). (Delegate to `harness-reverse-engineering`)

## Mandatory Invariants Checklist

- [ ] **SARIF Consumer Hub**: Preserve upstream SARIF tool/rule attribution when fusing findings.
- [ ] **Passive Verification Only**: Never send active attack traffic to external hosts.
