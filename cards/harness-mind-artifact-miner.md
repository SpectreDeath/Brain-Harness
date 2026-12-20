---
schema: "harness_card/1"
name: "harness-mind-artifact-miner"
domain: "memory_and_epistemics"
icm_form: "record_library"
version: "1.0.0"
cli: ".agents/skills/mind-reader/scripts/mind_cli.py"
capabilities: ["brain_artifact_mining", "temp_sandbox_salvage", "timeline_reconstruction", "questio_dialectical_gate"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1", "envelope/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-memory-graph", "harness-repo-plugin-forge"]
invariants: ["Non-Destructive Salvage", "Questio Gate Required"]
---

```ascii
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-mind-artifact-miner                                                                                                                                                   │
│ Category: memory_and_epistemics                                                                                                                                                      │
│ Version: 1.0.0                                                                                                                                                                       │
│ Invocation: python .agents/skills/mind-reader/scripts/mind_cli.py                                                                                                                    │
│ Triggers: "mind", "brain", "temp", "sandbox", "questio", "reflection", "timeline", "salvage"                                                                                         │
│ Requires: "json/any"                                                                                                                                                                 │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1", "envelope/1"                                                                                                              │
│ Target: Mine foreign IDE brains, conversation artifacts, and ephemeral pytest/system temp sandboxes into reusable engineering rubrics gated by Aquinas-style dialectical reflection. │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# External IDE Brain, Temp Pytest Sandbox & Dialectical Reflection Miner Harness (`harness-mind-artifact-miner`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Mine foreign IDE brains, conversation artifacts, and ephemeral pytest/system temp sandboxes into reusable engineering rubrics gated by Aquinas-style dialectical reflection.
- **Epistemic Stance:** Dialectical salvage: salvage recurring failure patterns from ephemeral artifacts only after Questio adversarial challenge.
- **ICM Form:** `record_library` | **Core Package:** `mind_core`

### Use Cases

- **Use Case 1:** Extract plan evolutions, visual DAG briefs, and scratch utilities from IDE brain stores and %TEMP% pytest sandboxes.
- **Use Case 2:** Run structured Aquinas-style adversarial objection and reply reflection before irreversible architectural changes.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Scan Sandboxes** | Safely inspect exported sandbox or artifact timelines | `salvaged_items` | Read-only bounded scan without destructive temp clean |
| **Stage 2: Reconstruct Timeline** | Order tool steps and failure modes chronologically | `timeline_model` | Timeline causality reconstructed |
| **Stage 3: Questio Gate** | Challenge synthesized rubrics via Aquinas objections/replies | `gated_rubrics` | All objections addressed with evidence |
| **Stage 4: Export Findings** | Emit pipeline_report/1 and kg_triples/1 | `kg_triples/1` | Rubric lineage sealed |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/mind-reader/scripts/mind_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/mind_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `salvage-sandbox` | `python .agents/skills/mind-reader/scripts/mind_cli.py salvage-sandbox` | Scan a sandbox directory read-only, indexing reusable scripts while quarantining secrets. |
| `mine-timeline` | `python .agents/skills/mind-reader/scripts/mind_cli.py mine-timeline` | Order IDE brain plan-revision events deterministically. |
| `questio-gate` | `python .agents/skills/mind-reader/scripts/mind_cli.py questio-gate` | Verify Objections, Sed Contra, Respondeo & Replies before irreversible mutations. |
| `inspect-bundle` | `python .agents/skills/mind-reader/scripts/mind_cli.py inspect-bundle` | Verify bundle/2 schema, digest, and facet integrity. |
| `kg-export` | `python .agents/skills/mind-reader/scripts/mind_cli.py kg-export` | Export bundle/2 facts as typed kg_triples/1 records. |
| `mine-conversations` | `python .agents/skills/mind-reader/scripts/mind_cli.py mine-conversations` | Reflect read-only on an Antigravity conversations directory (.db SQLite WAL + .pb). |
| `run-pipeline` | `python .agents/skills/mind-reader/scripts/mind_cli.py run-pipeline` | Run the end-to-end mind artifact mining & Questio gate pipeline. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse harness-mind-artifact-miner triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit harness-mind-artifact-miner triples with SHACL-AF / PROV-O ontology policies |

## Anti-Patterns

- **Do NOT use for `ebbinghaus_memory_decay`** — Bi-temporal Graphiti/OKF working-memory decay governance belongs to harness-memory-graph. (Delegate to `harness-memory-graph`)
- **Do NOT use for `github_plugin_scaffolding`** — External GitHub repository plugin scaffolding belongs to harness-repo-plugin-forge. (Delegate to `harness-repo-plugin-forge`)

## Mandatory Invariants Checklist

- [ ] **Non-Destructive Salvage**: Never delete or mutate external IDE brain or temp directories.
- [ ] **Questio Gate Required**: No salvaged heuristic becomes a rubric without adversarial verification.
