# Context & Token Economy Auditor Harness (`harness-context-economizer`)

## Mission

Audit AGENTS.md, skills, and documentation surfaces for prompt bloat, link drift, and multi-layer rule collisions prior to spawning or release.

## Use Cases

- **Use Case 1:** Audit AGENTS.md line caps, Rule 44 skill description budgets, and relative documentation links across domain boundaries.
- **Use Case 2:** Profile high-token tool observations and compress multi-turn context payloads deterministically.

## Out of Scope

- Do NOT use for GPU kernel sparse-attention tuning or BigQuery data warehouse ETL
- Do NOT use for Binary reverse engineering or security exploit triage

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-context-economizer_2ab8fab4` |
| Graph Source | `cluster_19_headroom_context_optimizer (cohesion=0.50, bridges=12)` |
| ICM Form | `context_map` |

## Quick Start

Run standalone CLI, doc verification, and tests from this harness directory:

```powershell
python .agents/skills/token-economizer/scripts/ctx_cli.py run-pipeline fixtures/ctx_manifest.json --detail complete
python _tools/audit_docs.py
python -m pytest -q tests
```

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `headroom-context-optimizer` | [SKILL.md](.agents/skills/headroom-context-optimizer/SKILL.md) | [CARD.md](.agents/skills/headroom-context-optimizer/CARD.md) |
| `token-economizer` | [SKILL.md](.agents/skills/token-economizer/SKILL.md) | [CARD.md](.agents/skills/token-economizer/CARD.md) |
| `codebase-context-governor` | [SKILL.md](.agents/skills/codebase-context-governor/SKILL.md) | [CARD.md](.agents/skills/codebase-context-governor/CARD.md) |
| `repo-doc-synchronizer` | [SKILL.md](.agents/skills/repo-doc-synchronizer/SKILL.md) | [CARD.md](.agents/skills/repo-doc-synchronizer/CARD.md) |
| `context-anti-rot-sync` | [SKILL.md](.agents/skills/context-anti-rot-sync/SKILL.md) | [CARD.md](.agents/skills/context-anti-rot-sync/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki_20261028_headroom_context_optimization` | Headroom Context Optimization Layer: Content Routing, SmartCrusher, Cross-Context Retrieval (CCR), and Detector-Only Cache Alignment | `memory_and_epistemics` | `IMPORTED_UNVERIFIED` |
| `ki_20260913_repomap_01` | PageRanked AST Context Prioritization & Token Budget Pruning | `context_engineering` | `IMPORTED_UNVERIFIED` |
| `ki_20261024_icm_architect` | Interpretable Context Methodology (ICM): Folder Structure as Agent Architecture, Five-Layer Hierarchy, Three Primitives, and Verified Stage Checks | `context_engineering/architecture` | `IMPORTED_UNVERIFIED` |
| `ki_self_20260829_01` | Unified 5-Stage Pre-LLM Context Pipeline Seam | `context_engineering` | `IMPORTED_UNVERIFIED` |
| `ki_self_20260829_04` | Typed IoC Context Pipeline & Authoritative Swarm DAG Store | `agent_orchestration` | `IMPORTED_UNVERIFIED` |
| `ki_20260913_context_types_04` | Context Item Typing & Evidence Boundary Invariants | `context_engineering` | `IMPORTED_UNVERIFIED` |
