# Knowledge Graph & Ontology Pipeline Harness (`harness-knowledge-graph`)

## Mission

Model domain ontologies under Gruber criteria and ingest governed tabular corpora into Neo4j property graphs or recursive SQL CTE hierarchies.

## Use Cases

- **Use Case 1:** Validate domain ontology precision and coverage before generating idempotent Cypher ingestion pipelines.
- **Use Case 2:** Verify termination bounds on recursive SQL CTE hierarchy queries.

## Out of Scope

- Do NOT use for Kubernetes cluster security auditing or UI primitive styling
- Do NOT use for Unverified free-form text clustering without source lineage

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-knowledge-graph_d6e459fd` |
| Graph Source | `cluster_13_knowledge_graph_pipeline (cohesion=0.50, bridges=3)` |
| ICM Form | `knowledge_bundle` |

## Quick Start

Run standalone CLI, doc verification, and tests from this harness directory:

```powershell
python .agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py run-pipeline fixtures/kg_manifest.json --detail complete
python _tools/audit_docs.py
python -m pytest -q tests
```

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `knowledge-graph-pipeline` | [SKILL.md](.agents/skills/knowledge-graph-pipeline/SKILL.md) | [CARD.md](.agents/skills/knowledge-graph-pipeline/CARD.md) |
| `neo4j-knowledge-graph-architect` | [SKILL.md](.agents/skills/neo4j-knowledge-graph-architect/SKILL.md) | [CARD.md](.agents/skills/neo4j-knowledge-graph-architect/CARD.md) |
| `sql-recursive-graph-traversal` | [SKILL.md](.agents/skills/sql-recursive-graph-traversal/SKILL.md) | [CARD.md](.agents/skills/sql-recursive-graph-traversal/CARD.md) |
| `ontological-engineering-coach` | [SKILL.md](.agents/skills/ontological-engineering-coach/SKILL.md) | [CARD.md](.agents/skills/ontological-engineering-coach/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki_epistemic_graph_traversal_evidence_boundary` | Epistemic Graph Traversal and the Relation-vs-Inference Boundary | `data_engineering` | `IMPORTED_UNVERIFIED` |
| `ki_ontological_engineering_gruber_criteria` | Gruber's 5 Criteria for Robust Knowledge Modeling | `data_engineering/modeling` | `IMPORTED_UNVERIFIED` |
| `ki-getzep-community-clustering-and-typed-ontology` | GetZep: Weighted Label Propagation Communities, Per-Group Sequential Queues & Typed Ontology Builder | `memory_and_epistemics` | `IMPORTED_UNVERIFIED` |
| `ki-trustgraph-ontology-rag-subclass-validation` | TrustGraph: OntologyRAG Small-Schema Bypass & Cycle-Safe Subclass Domain/Range Validation | `memory_and_epistemics` | `IMPORTED_UNVERIFIED` |
| `ki_20260824_repo_01` | Bi-Temporal Edge Invalidation in Dynamic Knowledge Graphs | `memory_and_epistemics` | `IMPORTED_UNVERIFIED` |
| `ki_self_20260903_02` | Skill Knowledge Graph Catalog Summary & Match Key Standardization | `agent_orchestration/skills` | `IMPORTED_UNVERIFIED` |
