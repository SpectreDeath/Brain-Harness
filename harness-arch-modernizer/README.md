# Architecture Deepening & Monolith Decomposition Harness (`harness-arch-modernizer`)

## Mission

Map causal DAG seams, isolate legacy blast radii, and decompose monolithic modules behind characterization tests with bounded stage contracts.

## Use Cases

- **Use Case 1:** Inventory domain nouns and workflow verbs under objects/ and processes/ before refactoring tightly coupled modules.
- **Use Case 2:** Split monolithic files above 200 lines behind characterization test safety nets cleanly.

## Out of Scope

- Do NOT use for Ad-hoc binary disassembly or network forensic packet captures
- Do NOT use for Greenfield visual design or unstructured prose editing

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-arch-modernizer_8ce8b20e` |
| Graph Source | `cluster_11_architecture_deepening_workflow (cohesion=0.17, bridges=13)` |
| ICM Form | `system_map` |

## Quick Start

Run standalone CLI, doc verification, and tests from this harness directory:

```powershell
python .agents/skills/architecture-deepening-workflow/scripts/arch_cli.py run-pipeline fixtures/arch_manifest.json --detail complete
python _tools/audit_docs.py
python -m pytest -q tests
```

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `architecture-deepening-workflow` | [SKILL.md](.agents/skills/architecture-deepening-workflow/SKILL.md) | [CARD.md](.agents/skills/architecture-deepening-workflow/CARD.md) |
| `monolith-decomposition-engine` | [SKILL.md](.agents/skills/monolith-decomposition-engine/SKILL.md) | [CARD.md](.agents/skills/monolith-decomposition-engine/CARD.md) |
| `data-topology-mapper` | [SKILL.md](.agents/skills/data-topology-mapper/SKILL.md) | [CARD.md](.agents/skills/data-topology-mapper/CARD.md) |
| `legacy-modernization-pipeline` | [SKILL.md](.agents/skills/legacy-modernization-pipeline/SKILL.md) | [CARD.md](.agents/skills/legacy-modernization-pipeline/CARD.md) |
| `deepen-architecture` | [SKILL.md](.agents/skills/deepen-architecture/SKILL.md) | [CARD.md](.agents/skills/deepen-architecture/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki_20261014_70_cycle_deepening_corpus` | Empirical 70-Cycle Architecture Deepening and Monolith Decomposition Corpus | `developer_experience/architecture` | `IMPORTED_UNVERIFIED` |
| `ki-deepening-cycle-history` | Architecture Deepening Cycle History — Cycle 2026-09-01 | `developer_experience` | `IMPORTED_UNVERIFIED` |
| `ki_self_20261003_04` | Dual-Store Autobiographical Memory Federation Architecture | `developer_experience/architecture` | `IMPORTED_UNVERIFIED` |
| `ki_self_20260907_04` | Architecture Deepening Loop Convergence & Verification Metrics | `developer_experience/velocity` | `IMPORTED_UNVERIFIED` |
| `ki_20261024_icm_architect` | Interpretable Context Methodology (ICM): Folder Structure as Agent Architecture, Five-Layer Hierarchy, Three Primitives, and Verified Stage Checks | `context_engineering/architecture` | `IMPORTED_UNVERIFIED` |
| `ki_self_20260907_01` | Deep-Module 3-Layer Architecture Graduation Pattern | `developer_experience/architecture` | `IMPORTED_UNVERIFIED` |
