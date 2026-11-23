# harness-knowledge-graph

Knowledge Graph & Ontology Pipeline Harness (`domain=data_engineering`, ICM form: `knowledge_bundle`).

## Routing Table
- Overview & Quick Start: [README.md](README.md)
- Operational Contracts: [CONTEXT.md](CONTEXT.md)
- Worked Use Cases: [docs/USE_CASES.md](docs/USE_CASES.md)
- Graph & KI Provenance: [docs/PROVENANCE.md](docs/PROVENANCE.md)
- Operations Runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md)
- Factory Voice: [_shared/voice.md](_shared/voice.md)

## Included Skills (5)
- `icm-workspace-architect`: [.agents/skills/icm-workspace-architect/SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md)
- `knowledge-graph-pipeline`: [.agents/skills/knowledge-graph-pipeline/SKILL.md](.agents/skills/knowledge-graph-pipeline/SKILL.md)
- `neo4j-knowledge-graph-architect`: [.agents/skills/neo4j-knowledge-graph-architect/SKILL.md](.agents/skills/neo4j-knowledge-graph-architect/SKILL.md)
- `sql-recursive-graph-traversal`: [.agents/skills/sql-recursive-graph-traversal/SKILL.md](.agents/skills/sql-recursive-graph-traversal/SKILL.md)
- `ontological-engineering-coach`: [.agents/skills/ontological-engineering-coach/SKILL.md](.agents/skills/ontological-engineering-coach/SKILL.md)

## Domain Rules
- Read `CONTEXT.md` before running any stage; stay within `<8,000` tokens per step.
- Stage learnings via `harness spawn propose`; never auto-adopt or raw-merge into Prime.
