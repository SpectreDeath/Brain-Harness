---
schema: "harness_card/1"
name: "harness-memory-graph"
domain: "memory_and_epistemics"
icm_form: "context_map"
version: "1.0.0"
cli: ".agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py"
capabilities: ["ebbinghaus_memory_decay", "minhash_lsh_dedup", "rrf_mmr_reranking", "okf_bm25_scoping", "epistemic_promotion", "governed_memory_promotion"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1", "envelope/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-ontology-spider", "harness-reverse-engineering"]
invariants: ["Bi-Temporal Consistency", "Zero Brain DB Writes"]
---

```ascii
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-memory-graph                                                                                                                                                                                  │
│ Category: memory_and_epistemics                                                                                                                                                                              │
│ Version: 1.0.0                                                                                                                                                                                               │
│ Invocation: python .agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py                                                                                                                              │
│ Triggers: "memory", "ebbinghaus", "decay", "minhash", "lsh", "bm25", "retrieval", "dedup"                                                                                                                    │
│ Requires: "json/any"                                                                                                                                                                                         │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1", "envelope/1"                                                                                                                                      │
│ Target: Govern agent working-memory retention, bi-temporal Graphiti/Zep normalization, MinHash/LSH entity dedup, RRF/MMR reranking, Git-native OKF BM25 scoping, and 8-state epistemic promotion lifecycles. │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Bi-Temporal Memory Graph, OKF & Epistemic Lifecycle Harness (`harness-memory-graph`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Govern agent working-memory retention, bi-temporal Graphiti/Zep normalization, MinHash/LSH entity dedup, RRF/MMR reranking, Git-native OKF BM25 scoping, and 8-state epistemic promotion lifecycles.
- **Epistemic Stance:** Bi-temporal memory rigor: separate valid_at event time from observed_at transaction time and model exponential Ebbinghaus decay explicitly.
- **ICM Form:** `context_map` | **Core Package:** `mem_core`

### Use Cases

- **Use Case 1:** Normalize bi-temporal assertions against reference timestamps, deduplicate high-entropy entities via MinHash/LSH, and tune RRF/MMR retrieval reranking.
- **Use Case 2:** Scope pre-edit OKF knowledge bundles via BM25 ranking and govern cross-turn Ebbinghaus decay multipliers and knowledge promotion gates.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Normalize Timeline** | Align bi-temporal valid_at/invalid_at timestamps | `temporal_records` | All memory edges carry deterministic timestamps |
| **Stage 2: Deduplicate & Score** | Apply MinHash/LSH deduplication and Ebbinghaus retention curves | `scored_memories` | Retention weights within [0, 1] |
| **Stage 3: Rerank & Promote** | Compute RRF/MMR relevance and evaluate 8-state promotion gates | `memory_verdict` | OKF BM25 and lifecycle states verified |
| **Stage 4: Export Memory Triples** | Emit pipeline_report/1 and kg_triples/1 | `kg_triples/1` | Memory edges sealed |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/mem_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `eval-decay` | `python .agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py eval-decay` | Compute Ebbinghaus retention and 8-state epistemic lifecycle transitions. |
| `dedup-entities` | `python .agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py dedup-entities` | Gate low-entropy noise and cluster duplicates via 32-perm MinHash/LSH. |
| `rank-okf` | `python .agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py rank-okf` | Rank OKF knowledge chunks via Okapi BM25. |
| `curate-traps` | `python .agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py curate-traps` | Consolidate killed levers into a capped mechanism-level dead-end traps ledger. |
| `inspect-bundle` | `python .agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py inspect-bundle` | Verify bundle/2 schema, digest, and facet integrity. |
| `kg-export` | `python .agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py kg-export` | Export bundle/2 facts as typed kg_triples/1 records. |
| `propose-promotion` | `python .agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py propose-promotion` | Create a fail-closed governed promotion proposal from a captured memory JSON file. |
| `gate-promotion` | `python .agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py gate-promotion` | Evaluate a promotion proposal against held-out paired A/B scores via Student-t CI lower bound. |
| `demote-promotion` | `python .agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py demote-promotion` | Non-destructively demote or roll back a promoted memory asset to its prior snapshot. |
| `promotion-pipeline` | `python .agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py promotion-pipeline` | Run governed memory promotion proposal, grove A/B CI gate, and optional rollback pipeline. |
| `run-pipeline` | `python .agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py run-pipeline` | Run the end-to-end memory-graph pipeline. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse harness-memory-graph triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit harness-memory-graph triples with SHACL-AF / PROV-O ontology policies |

## Anti-Patterns

- **Do NOT use for `formal_dialog_closure`** — Formal SWI-Prolog .dialog closures and SHACL-AF triple filtering belong to harness-ontology-spider. (Delegate to `harness-ontology-spider`)
- **Do NOT use for `binary_disassembly`** — Static binary reverse engineering belongs to harness-reverse-engineering. (Delegate to `harness-reverse-engineering`)

## Mandatory Invariants Checklist

- [ ] **Bi-Temporal Consistency**: Never overwrite historical memory states destructively; record validity intervals.
- [ ] **Zero Brain DB Writes**: Simulate and emit memory bundles without mutating live Brain SQLite stores.
