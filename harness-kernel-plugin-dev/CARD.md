---
schema: "harness_card/1"
name: "harness-kernel-plugin-dev"
domain: "software_engineering"
icm_form: "system_map"
version: "1.0.0"
cli: ".agents/skills/plugin-seam-and-mirror-auditor/scripts/kpd_cli.py"
capabilities: ["servicekey_dag_audit", "ast_mirror_parity", "dataclass_rule12_audit", "shift_left_security_scan", "plugin_contract_verification"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-arch-modernizer", "harness-self-evolution"]
invariants: ["Rule 12 Conformance", "No Brain Mutation"]
---

```ascii
┌───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-kernel-plugin-dev                                                                                                                                                                  │
│ Category: software_engineering                                                                                                                                                                    │
│ Version: 1.0.0                                                                                                                                                                                    │
│ Invocation: python .agents/skills/plugin-seam-and-mirror-auditor/scripts/kpd_cli.py                                                                                                               │
│ Triggers: "kernel", "plugin", "servicekey", "parity", "mirrors", "harness", "audit"                                                                                                               │
│ Requires: "json/any"                                                                                                                                                                              │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1"                                                                                                                                         │
│ Target: Audit Brain Harness ServiceKey IoC DAG seams and AST documentation mirrors, enforce slotted/frozen dataclass architectures, and run adversarial and shift-left pre-commit security gates. │
└───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Brain Harness Kernel, IoC Seam Auditor, Slotted Models & Shift-Left Security Harness (`harness-kernel-plugin-dev`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Audit Brain Harness ServiceKey IoC DAG seams and AST documentation mirrors, enforce slotted/frozen dataclass architectures, and run adversarial and shift-left pre-commit security gates.
- **Epistemic Stance:** Contract-first kernel integrity: verify ServiceKey typing, Rule 12 slotted frozen dataclasses, and AST/doc parity statically.
- **ICM Form:** `system_map` | **Core Package:** `kpd_core`

### Use Cases

- **Use Case 1:** Audit IoC ServiceKey DAG topology, adversarial entrypoint parameter fuzzing, and AST doc mirroring across plugins.
- **Use Case 2:** Enforce slotted frozen dataclasses and intercept secrets or SAST flaws via pre-commit security gates.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Inspect Seams** | Verify ServiceKey provides/requires declarations | `seam_map` | No cyclic IoC dependencies or untyped raw keys |
| **Stage 2: Audit Dataclasses & Mirrors** | Check Rule 12 frozen/slots compliance and mirror parity | `mirror_report` | AST and doc mirrors synchronized |
| **Stage 3: Run Shift-Left Gates** | Scan plugin manifests and RE drivers for boundary violations | `security_gate` | Zero shift-left gate failures |
| **Stage 4: Export Kernel KG** | Emit pipeline_report/1 and kg_triples/1 | `kg_triples/1` | Kernel seam triples sealed |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/plugin-seam-and-mirror-auditor/scripts/kpd_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/kpd_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `audit-dag` | `python .agents/skills/plugin-seam-and-mirror-auditor/scripts/kpd_cli.py audit-dag` | Audit plugin ServiceKey provides/requires DAG for cycles and dangling dependencies. |
| `audit-mirror` | `python .agents/skills/plugin-seam-and-mirror-auditor/scripts/kpd_cli.py audit-mirror` | Verify Python AST public functions match manifest-declared entrypoints. |
| `audit-dataclass` | `python .agents/skills/plugin-seam-and-mirror-auditor/scripts/kpd_cli.py audit-dataclass` | Audit Python source for Rule 12 slotted/frozen dataclasses and wildcard imports. |
| `audit-types` | `python .agents/skills/plugin-seam-and-mirror-auditor/scripts/kpd_cli.py audit-types` | Audit Python AST for boundary type annotations, Any leaks, typing.cast(), and blind # type: ignore. |
| `scan-shift-left` | `python .agents/skills/plugin-seam-and-mirror-auditor/scripts/kpd_cli.py scan-shift-left` | Scan a staged file for secrets, blank suppressions, and SAST sinks. |
| `audit-driver` | `python .agents/skills/plugin-seam-and-mirror-auditor/scripts/kpd_cli.py audit-driver` | Evaluate re_core kernel-driver facets (.ko/__ksymtab_gpl or .sys WDM/WDF APIs). |
| `inspect-bundle` | `python .agents/skills/plugin-seam-and-mirror-auditor/scripts/kpd_cli.py inspect-bundle` | Inspect and verify a kpd_core.bundle/2 file. |
| `kg-export` | `python .agents/skills/plugin-seam-and-mirror-auditor/scripts/kpd_cli.py kg-export` | Export kpd_core.kg_triples/1 triples for harness-knowledge-graph. |
| `run-pipeline` | `python .agents/skills/plugin-seam-and-mirror-auditor/scripts/kpd_cli.py run-pipeline` | Run the end-to-end kernel-plugin-dev audit pipeline on a manifest. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse harness-kernel-plugin-dev triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit harness-kernel-plugin-dev triples with SHACL-AF / PROV-O ontology policies |

## Anti-Patterns

- **Do NOT use for `monolith_split_planning`** — Legacy monolith decomposition belongs to harness-arch-modernizer. (Delegate to `harness-arch-modernizer`)
- **Do NOT use for `compass_evolution`** — Evolutionary benchmark calibration belongs to harness-self-evolution. (Delegate to `harness-self-evolution`)

## Mandatory Invariants Checklist

- [ ] **Rule 12 Conformance**: Value models must use frozen slotted dataclasses where declared.
- [ ] **No Brain Mutation**: Audits read contracts passively without mutating Brain Harness runtime state.
