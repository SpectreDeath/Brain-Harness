# Formal Ontology Reasoning, SHACL-AF Governance & Vault Audit Harness (`harness-ontology-spider`)

## Mission

Query, traverse, and audit Knowledge Vaults and domain ontologies using SWI-Prolog/Python .dialog logic, Laya attribute-entropy ranking, SHACL-AF policies, PROV-O explainability, and bi-temporal as_of checks.

## Use Cases

- **Use Case 1:** Execute formal .dialog transitive, shortest-path, closed-world negation, and cardinality queries alongside Laya entropy attribute ranking over .harness/knowledge/.
- **Use Case 2:** Enforce SHACL-AF triple filtering, cycle-safe subClassOf validation, dual named-graph PROV-O traces, and bi-temporal edge normalization.

## Out of Scope

- Do NOT use for Neo4j Cypher UNWIND batch ETL or relational recursive SQL CTE pipelines (use harness-knowledge-graph)
- Do NOT use for Fuzzy embedding similarity searches where exact logical closures are required
- Do NOT use for Unbounded cyclic traversals without acyclicity verification

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-ontology-spider_25c42a72` |
| Graph Source | `cluster_08_ebbinghaus_memory_governor (cohesion=0.10, bridges=8)` |
| ICM Form | `system_map` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-ontology-spider validate
harness dock run harness-ontology-spider audit-docs
harness dock run harness-ontology-spider icm-audit
harness dock run harness-ontology-spider icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `ontology-spider` | [SKILL.md](.agents/skills/ontology-spider/SKILL.md) | [CARD.md](.agents/skills/ontology-spider/CARD.md) |
| `trustgraph-ontology-governor` | [SKILL.md](.agents/skills/trustgraph-ontology-governor/SKILL.md) | [CARD.md](.agents/skills/trustgraph-ontology-governor/CARD.md) |
| `graphiti-zep-memory-governor` | [SKILL.md](.agents/skills/graphiti-zep-memory-governor/SKILL.md) | [CARD.md](.agents/skills/graphiti-zep-memory-governor/CARD.md) |
| `ontological-engineering-coach` | [SKILL.md](.agents/skills/ontological-engineering-coach/SKILL.md) | [CARD.md](.agents/skills/ontological-engineering-coach/CARD.md) |
| `epistemic-memory-lifecycle` | [SKILL.md](.agents/skills/epistemic-memory-lifecycle/SKILL.md) | [CARD.md](.agents/skills/epistemic-memory-lifecycle/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki-trustgraph-ontology-rag-subclass-validation` | TrustGraph: OntologyRAG Small-Schema Bypass & Cycle-Safe Subclass Domain/Range Validation | `memory_and_epistemics` | `VERIFIED` |
| `ki-trustgraph-shacl-af-policy-filter` | TrustGraph: SHACL-AF Subject-IRI Policy Filter, Bounded Query/Node Caches & Open-Mode Fallback | `memory_and_epistemics` | `VERIFIED` |
| `ki-getzep-community-clustering-and-typed-ontology` | GetZep: Weighted Label Propagation Communities, Per-Group Sequential Queues & Typed Ontology Builder | `memory_and_epistemics` | `VERIFIED` |
| `ki_ontological_engineering_gruber_criteria` | Gruber's 5 Criteria for Robust Knowledge Modeling | `data_engineering/modeling` | `VERIFIED` |
| `ki-getzep-graphiti-bitemporal-edge-normalization` | Graphiti: Bi-Temporal Edge Timelines, Future-Tense Clamping & Contradiction Invalidation | `memory_and_epistemics` | `VERIFIED` |
| `ki-trustgraph-laya-onnx-entropy-decision-scoring` | TrustGraph: Laya ONNX Decision Scoring, Temperature Clamping, Normalized Entropy Confidence & Head-Budgeting | `memory_and_epistemics` | `VERIFIED` |
