---
schema: "harness_card/1"
name: "harness-arch-modernizer"
domain: "architecture"
icm_form: "system_map"
version: "1.0.0"
cli: ".agents/skills/architecture-deepening-workflow/scripts/arch_cli.py"
capabilities: ["ast_hotspot_scan", "dependency_dag_mapping", "monolith_split_planning", "deep_module_seams", "blast_radius_analysis", "spannercg_code_graph"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-reverse-engineering", "harness-security-forensics"]
invariants: ["Acyclic Seams", "Passive Analysis"]
---

```ascii
┌────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-arch-modernizer                                                                                                                         │
│ Category: architecture                                                                                                                                 │
│ Version: 1.0.0                                                                                                                                         │
│ Invocation: python .agents/skills/architecture-deepening-workflow/scripts/arch_cli.py                                                                  │
│ Triggers: "architecture", "refactoring", "deep-modules", "seam", "coupling", "dag", "python"                                                           │
│ Requires: "json/any"                                                                                                                                   │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1"                                                                                              │
│ Target: Map causal DAG seams, isolate legacy blast radii, and decompose monolithic modules behind characterization tests with bounded stage contracts. │
└────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Architecture Deepening & Monolith Decomposition Harness (`harness-arch-modernizer`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Map causal DAG seams, isolate legacy blast radii, and decompose monolithic modules behind characterization tests with bounded stage contracts.
- **Epistemic Stance:** Seam-first structural refactoring: quantify coupling, cyclic dependencies, and characterization safety before splitting modules.
- **ICM Form:** `system_map` | **Core Package:** `arch_core`

### Use Cases

- **Use Case 1:** Inventory domain nouns and workflow verbs under objects/ and processes/ before refactoring tightly coupled modules.
- **Use Case 2:** Split monolithic files above 200 lines behind characterization test safety nets cleanly.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Scan Hotspots** | Identify high-fanout and oversized modules via AST | `hotspot_inventory` | Module metrics extracted purely passively |
| **Stage 2: Map Causal DAG** | Construct module dependency DAG and detect cycles | `module_dag` | All dependency edges and cycles enumerated |
| **Stage 3: Plan Seam Split** | Propose strangler seams and characterization boundaries | `split_plan` | Split preserves public interfaces |
| **Stage 4: Export Lineage** | Emit pipeline_report/1 and kg_triples/1 | `kg_triples/1` | Triples include structural provenance |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/architecture-deepening-workflow/scripts/arch_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/arch_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `scan-hotspots` | `python .agents/skills/architecture-deepening-workflow/scripts/arch_cli.py scan-hotspots` | Scan Python modules for Rule 11 line-count, nesting, and shallow-module hotspots. |
| `map-dag` | `python .agents/skills/architecture-deepening-workflow/scripts/arch_cli.py map-dag` | Build causal module import DAG, detect cycles, and compute blast radii. |
| `plan-split` | `python .agents/skills/architecture-deepening-workflow/scripts/arch_cli.py plan-split` | Propose cohesive symbol clusters for decomposing a Python monolith. |
| `inspect-bundle` | `python .agents/skills/architecture-deepening-workflow/scripts/arch_cli.py inspect-bundle` | Inspect and verify an arch_core.bundle/2 file. |
| `kg-export` | `python .agents/skills/architecture-deepening-workflow/scripts/arch_cli.py kg-export` | Export arch_core.kg_triples/1 triples for harness-knowledge-graph. |
| `codegraph-index` | `python .agents/skills/architecture-deepening-workflow/scripts/arch_cli.py codegraph-index` | Index Python symbols, imports, and call edges from a declared root using static AST. |
| `codegraph-query` | `python .agents/skills/architecture-deepening-workflow/scripts/arch_cli.py codegraph-query` | Query a spannercg index envelope JSON file or declared directory root. |
| `codegraph-pipeline` | `python .agents/skills/architecture-deepening-workflow/scripts/arch_cli.py codegraph-pipeline` | Run bounded static AST spannercg indexing and query pipeline emitting a KG-ready bundle. |
| `run-pipeline` | `python .agents/skills/architecture-deepening-workflow/scripts/arch_cli.py run-pipeline` | Run the end-to-end architecture modernization pipeline on a manifest. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse harness-arch-modernizer triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit harness-arch-modernizer triples with SHACL-AF / PROV-O ontology policies |

## Anti-Patterns

- **Do NOT use for `binary_disassembly`** — Ad-hoc binary disassembly and firmware analysis belong to harness-reverse-engineering. (Delegate to `harness-reverse-engineering`)
- **Do NOT use for `network_forensics`** — Network forensics and security vulnerability triage belong to harness-security-forensics. (Delegate to `harness-security-forensics`)

## Mandatory Invariants Checklist

- [ ] **Acyclic Seams**: Proposed decomposition must strictly reduce coupling without introducing import cycles.
- [ ] **Passive Analysis**: Scanning tools never execute untrusted target modules.
