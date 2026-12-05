# Repository & Trajectory Distiller Harness (`harness-repo-distiller`)

## Mission

Ingest external repositories and session trajectories in isolation, verifying verbatim quotes against raw sources and staging dual-file Knowledge Items for reviewed adoption.

## Use Cases

- **Use Case 1:** Inspect an external GitHub repository in isolation, capture verbatim raw excerpts under sources/raw/, verify quotes with harness icm quotes, and stage dual-file KIs via harness spawn propose.
- **Use Case 2:** Mine recorded execution trajectories or session artifacts into candidate skill briefs and isnad-audited concept notes without loading all Prime workspace skills.

## Out of Scope

- Do NOT use for Production Kubernetes deployment or runtime cluster remediation
- Do NOT use for Live network packet capture or exploit validation against remote targets
- Do NOT use for Unreviewed silent auto-adoption into Prime .harness/knowledge/ or raw git merge into main

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-repo-distiller_ba7f71b5` |
| Graph Source | `cluster_12_brain_artifact_miner (cohesion=0.50, bridges=10)` |
| ICM Form | `knowledge_bundle` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-repo-distiller validate
harness dock run harness-repo-distiller audit-docs
harness dock run harness-repo-distiller icm-audit
harness dock run harness-repo-distiller icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `repo-triad-forge` | [SKILL.md](.agents/skills/repo-triad-forge/SKILL.md) | [CARD.md](.agents/skills/repo-triad-forge/CARD.md) |
| `epistemic-isnad-audit` | [SKILL.md](.agents/skills/epistemic-isnad-audit/SKILL.md) | [CARD.md](.agents/skills/epistemic-isnad-audit/CARD.md) |
| `brain-artifact-miner` | [SKILL.md](.agents/skills/brain-artifact-miner/SKILL.md) | [CARD.md](.agents/skills/brain-artifact-miner/CARD.md) |
| `conversation-trajectory-miner` | [SKILL.md](.agents/skills/conversation-trajectory-miner/SKILL.md) | [CARD.md](.agents/skills/conversation-trajectory-miner/CARD.md) |
| `epistemic-memory-lifecycle` | [SKILL.md](.agents/skills/epistemic-memory-lifecycle/SKILL.md) | [CARD.md](.agents/skills/epistemic-memory-lifecycle/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki_self_20261002_04` | Continuous Reflection Daemon, JUnit Test Trajectory Harvesting & CI Distillation | `memory_and_epistemics/reflection` | `VERIFIED` |
| `ki_conversations_20261003_01` | Multi-Store Autobiographical Trajectory Mining with Proactor-Safe Read-Only Handshake | `memory_and_epistemics` | `VERIFIED` |
| `ki_20260821_05` | Cross-Brain Knowledge Distillation via TF-IDF | `memory_and_epistemics` | `VERIFIED` |
| `ki-literature-media-dual-lens-isnad-distillation` | Spawn Learning: knowledge_distillation (lit-media-forge-1) | `knowledge_distillation` | `VERIFIED` |
| `ki-mind-artifact-temp-salvage-and-questio-gate` | Spawn Learning: memory_and_epistemics (mind-artifact-miner-1) | `memory_and_epistemics` | `VERIFIED` |
| `ki_20260823_02` | High-Scale Trajectory Ingestion & Overlapping Token Indexing | `agent_orchestration` | `VERIFIED` |
