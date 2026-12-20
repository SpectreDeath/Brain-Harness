---
schema: "harness_card/1"
name: "harness-repo-plugin-forge"
domain: "plugin_engineering"
icm_form: "pipeline"
version: "1.0.0"
cli: ".agents/skills/external-repo-bridge-forge/scripts/rpf_cli.py"
capabilities: ["four_axis_repo_audit", "plugin_scaffolding_validation", "zero_fork_config_check", "bridge_pruning"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-literature-media-forge", "harness-mind-artifact-miner"]
invariants: ["Zero-Fork Discipline", "Subprocess Boundary"]
---

```ascii
┌───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-repo-plugin-forge                                                                                                                                                              │
│ Category: plugin_engineering                                                                                                                                                                  │
│ Version: 1.0.0                                                                                                                                                                                │
│ Invocation: python .agents/skills/external-repo-bridge-forge/scripts/rpf_cli.py                                                                                                               │
│ Triggers: "repo-audit", "four-axis", "plugin-forge", "brainbridge", "pruning", "zero-fork"                                                                                                    │
│ Requires: "json/any"                                                                                                                                                                          │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1"                                                                                                                                     │
│ Target: Introspect external GitHub repositories via 4-axis architectural audits and commit trajectories, and scaffold/validate sandboxed HarnessPlugin packages with zero-fork config bounds. │
└───────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Foreign Repository Ingestion, 4-Axis Audit & Sandboxed Plugin Forge Harness (`harness-repo-plugin-forge`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Introspect external GitHub repositories via 4-axis architectural audits and commit trajectories, and scaffold/validate sandboxed HarnessPlugin packages with zero-fork config bounds.
- **Epistemic Stance:** 4-axis architectural hygiene: evaluate modularity, isolation, test surface, and dependency footprint before wrapping any external repo.
- **ICM Form:** `pipeline` | **Core Package:** `rpf_core`

### Use Cases

- **Use Case 1:** Execute 4-axis repository audits and extract architectural commit trajectories from foreign Git repositories.
- **Use Case 2:** Scaffold and validate sandboxed HarnessPlugin packages with typed ServiceKey contracts and Diataxis documentation.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Audit Repository** | Score external repo across 4 architectural axes | `repo_audit` | All 4 axis scores computed deterministically |
| **Stage 2: Validate Plugin Spec** | Check HarnessPlugin provides/requires and sandbox bounds | `plugin_verdict` | Zero-fork configuration constraints satisfied |
| **Stage 3: Prune Bridge Surface** | Trim extraneous bridge adapters while keeping contract parity | `pruned_spec` | Minimal plugin surface validated |
| **Stage 4: Export Lineage** | Emit pipeline_report/1 and kg_triples/1 | `kg_triples/1` | Plugin architecture triples sealed |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/external-repo-bridge-forge/scripts/rpf_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/rpf_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `audit-repo` | `python .agents/skills/external-repo-bridge-forge/scripts/rpf_cli.py audit-repo` | Run a 4-axis architectural repo audit while pruning external/test fixture subtrees. |
| `validate-plugin` | `python .agents/skills/external-repo-bridge-forge/scripts/rpf_cli.py validate-plugin` | Validate HarnessPlugin ServiceKey contracts and zero-fork boundary config. |
| `prune-bridge` | `python .agents/skills/external-repo-bridge-forge/scripts/rpf_cli.py prune-bridge` | Prune BrainBridge noise paths and extract architectural commits. |
| `inspect-bundle` | `python .agents/skills/external-repo-bridge-forge/scripts/rpf_cli.py inspect-bundle` | Verify bundle/2 schema, digest, and facet integrity. |
| `kg-export` | `python .agents/skills/external-repo-bridge-forge/scripts/rpf_cli.py kg-export` | Export bundle/2 facts as typed kg_triples/1 records. |
| `run-pipeline` | `python .agents/skills/external-repo-bridge-forge/scripts/rpf_cli.py run-pipeline` | Run the end-to-end 4-axis audit, plugin validation & bridge pruning pipeline. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse harness-repo-plugin-forge triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit harness-repo-plugin-forge triples with SHACL-AF / PROV-O ontology policies |

## Anti-Patterns

- **Do NOT use for `temp_sandbox_salvage`** — IDE brain and temp sandbox mining belong to harness-mind-artifact-miner or harness-repo-distiller. (Delegate to `harness-mind-artifact-miner`)
- **Do NOT use for `book_chapter_distillation`** — Book, paper, and multimedia distillation belong to harness-literature-media-forge. (Delegate to `harness-literature-media-forge`)

## Mandatory Invariants Checklist

- [ ] **Zero-Fork Discipline**: Bridges wrap external code cleanly via adapters without unmaintainable forks.
- [ ] **Subprocess Boundary**: External repo code stays isolated behind typed contracts.
