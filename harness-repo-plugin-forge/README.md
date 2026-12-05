# Foreign Repository Ingestion, 4-Axis Audit & Sandboxed Plugin Forge Harness (`harness-repo-plugin-forge`)

## Mission

Introspect external GitHub repositories via 4-axis architectural audits and commit trajectories, and scaffold/validate sandboxed HarnessPlugin packages with zero-fork config bounds.

## Use Cases

- **Use Case 1:** Execute 4-axis repository audits and extract architectural commit trajectories from foreign Git repositories.
- **Use Case 2:** Scaffold and validate sandboxed HarnessPlugin packages with typed ServiceKey contracts and Diataxis documentation.

## Out of Scope

- Do NOT use for IDE session trajectory or temp sandbox mining (use harness-repo-distiller or harness-mind-artifact-miner)
- Do NOT use for Book, paper, or video multimedia transcript distillation (use harness-literature-media-forge)

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-repo-plugin-forge_6e908a64` |
| Graph Source | `cluster_04_external_repo_bridge_forge (cohesion=0.10, bridges=22)` |
| ICM Form | `pipeline` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-repo-plugin-forge validate
harness dock run harness-repo-plugin-forge audit-docs
harness dock run harness-repo-plugin-forge icm-audit
harness dock run harness-repo-plugin-forge icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `external-repo-bridge-forge` | [SKILL.md](.agents/skills/external-repo-bridge-forge/SKILL.md) | [CARD.md](.agents/skills/external-repo-bridge-forge/CARD.md) |
| `repo-to-plugin-forge` | [SKILL.md](.agents/skills/repo-to-plugin-forge/SKILL.md) | [CARD.md](.agents/skills/repo-to-plugin-forge/CARD.md) |
| `deep-repo-auditor` | [SKILL.md](.agents/skills/deep-repo-auditor/SKILL.md) | [CARD.md](.agents/skills/deep-repo-auditor/CARD.md) |
| `repo-reader` | [SKILL.md](.agents/skills/repo-reader/SKILL.md) | [CARD.md](.agents/skills/repo-reader/CARD.md) |
| `crafting-skills` | [SKILL.md](.agents/skills/crafting-skills/SKILL.md) | [CARD.md](.agents/skills/crafting-skills/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki-repo-plugin-forge-4axis-and-sandbox-validator` | Spawn Learning: plugin_engineering (repo-plugin-forge-1) | `plugin_engineering` | `VERIFIED` |
| `ki_google_repos_bridge` | Google Multi-Repository Architectural Bridge & Plugin Suite | `developer_experience` | `VERIFIED` |
| `ki-omarchy-quattro-bridge` | Omarchy Quattro Operating System Bridge & Domain-Partitioned Plugin Synthesis | `developer_experience` | `VERIFIED` |
| `ki_self_20261114_04_brainbridge_external_plugin_pruning` | BrainBridge Indexer Pruning of test_ingested_plugins and external Directories | `software_engineering` | `VERIFIED` |
| `ki_20260831_cellcog_04` | Monorepo Golden-Copy Multi-Channel Distribution & ClawHub Slug Optimization | `developer_experience` | `VERIFIED` |
| `ki_self_20260901_03` | Stateless MCP Scientific Bridge Isolation | `agent_orchestration` | `VERIFIED` |
