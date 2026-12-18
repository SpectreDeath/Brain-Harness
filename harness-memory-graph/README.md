# Bi-Temporal Memory Graph, OKF & Epistemic Lifecycle Harness (`harness-memory-graph`)

## Mission

Govern agent working-memory retention, bi-temporal Graphiti/Zep normalization, MinHash/LSH entity dedup, RRF/MMR reranking, Git-native OKF BM25 scoping, and 8-state epistemic promotion lifecycles.

## Use Cases

- **Use Case 1:** Normalize bi-temporal assertions against reference timestamps, deduplicate high-entropy entities via MinHash/LSH, and tune RRF/MMR retrieval reranking.
- **Use Case 2:** Scope pre-edit OKF knowledge bundles via BM25 ranking and govern cross-turn Ebbinghaus decay multipliers and knowledge promotion gates.

## Out of Scope

- Do NOT use for Formal SWI-Prolog .dialog closures or SHACL-AF triple policy filtering (use harness-ontology-spider)
- Do NOT use for Static binary reverse engineering or Kubernetes manifest auditing

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-memory-graph_f6afb898` |
| Graph Source | `cluster_08_ebbinghaus_memory_governor (cohesion=0.10, bridges=8)` |
| ICM Form | `context_map` |

## Quick Start

Run standalone CLI, doc verification, and tests from this harness directory:

```powershell
python .agents/skills/ebbinghaus-memory-governor/scripts/mem_cli.py run-pipeline fixtures/mem_manifest.json --detail complete
python _tools/audit_docs.py
python -m pytest -q tests
```

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `graphiti-zep-memory-governor` | [SKILL.md](.agents/skills/graphiti-zep-memory-governor/SKILL.md) | [CARD.md](.agents/skills/graphiti-zep-memory-governor/CARD.md) |
| `ebbinghaus-memory-governor` | [SKILL.md](.agents/skills/ebbinghaus-memory-governor/SKILL.md) | [CARD.md](.agents/skills/ebbinghaus-memory-governor/CARD.md) |
| `okf-memory-governor` | [SKILL.md](.agents/skills/okf-memory-governor/SKILL.md) | [CARD.md](.agents/skills/okf-memory-governor/CARD.md) |
| `epistemic-memory-lifecycle` | [SKILL.md](.agents/skills/epistemic-memory-lifecycle/SKILL.md) | [CARD.md](.agents/skills/epistemic-memory-lifecycle/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki-getzep-graphiti-bitemporal-edge-normalization` | Graphiti: Bi-Temporal Edge Timelines, Future-Tense Clamping & Contradiction Invalidation | `memory_and_epistemics` | `IMPORTED_UNVERIFIED` |
| `ki-getzep-graphiti-hybrid-rrf-mmr-reranking` | Graphiti: Hybrid BM25/Vector RRF Fusion, Maximal Marginal Relevance & Shortest-Hop Node Distance Reranking | `memory_and_epistemics` | `IMPORTED_UNVERIFIED` |
| `ki-getzep-graphiti-minhash-lsh-entity-dedup` | Graphiti: Shannon Entropy Gate, 32-Perm MinHash/LSH Entity Deduplication & Dangling Endpoint Pruning | `memory_and_epistemics` | `IMPORTED_UNVERIFIED` |
| `ki_self_20261019_memory_decay_01` | Ebbinghaus Forgetting Curves and Cognitive Working Memory Retention | `memory_and_epistemics` | `IMPORTED_UNVERIFIED` |
| `ki_20260824_repo_01` | Bi-Temporal Edge Invalidation in Dynamic Knowledge Graphs | `memory_and_epistemics` | `IMPORTED_UNVERIFIED` |
| `ki-getzep-community-clustering-and-typed-ontology` | GetZep: Weighted Label Propagation Communities, Per-Group Sequential Queues & Typed Ontology Builder | `memory_and_epistemics` | `IMPORTED_UNVERIFIED` |
