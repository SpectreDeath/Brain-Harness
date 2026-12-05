# Books, Technical Literature & Multimedia-to-Skill / Knowledge Vault Forge Harness (`harness-literature-media-forge`)

## Mission

Distill non-fiction books, technical papers, lectures, and multimedia video transcripts into deep-module agent skills and isnad-verified Knowledge Vault items.

## Use Cases

- **Use Case 1:** Transform books, research papers, and technical chapters into deep-module SKILL.md + CARD.md packages.
- **Use Case 2:** Ingest video lectures and media transcripts into cryptographically verified Knowledge Vault items.

## Out of Scope

- Do NOT use for External GitHub repository plugin wrapping (use harness-repo-plugin-forge)
- Do NOT use for Small-N Wilson confidence interval skill assurance grading (use harness-skill-factory)

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-literature-media-forge_ed7fffbd` |
| Graph Source | `cluster_04_external_repo_bridge_forge (cohesion=0.10, bridges=19)` |
| ICM Form | `knowledge_bundle` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-literature-media-forge validate
harness dock run harness-literature-media-forge audit-docs
harness dock run harness-literature-media-forge icm-audit
harness dock run harness-literature-media-forge icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `book-to-skill-forge` | [SKILL.md](.agents/skills/book-to-skill-forge/SKILL.md) | [CARD.md](.agents/skills/book-to-skill-forge/CARD.md) |
| `deep-skill-forge` | [SKILL.md](.agents/skills/deep-skill-forge/SKILL.md) | [CARD.md](.agents/skills/deep-skill-forge/CARD.md) |
| `multimedia-intelligence-forge` | [SKILL.md](.agents/skills/multimedia-intelligence-forge/SKILL.md) | [CARD.md](.agents/skills/multimedia-intelligence-forge/CARD.md) |
| `media-to-vault-pipeline` | [SKILL.md](.agents/skills/media-to-vault-pipeline/SKILL.md) | [CARD.md](.agents/skills/media-to-vault-pipeline/CARD.md) |
| `epistemic-memory-lifecycle` | [SKILL.md](.agents/skills/epistemic-memory-lifecycle/SKILL.md) | [CARD.md](.agents/skills/epistemic-memory-lifecycle/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki-literature-media-dual-lens-isnad-distillation` | Spawn Learning: knowledge_distillation (lit-media-forge-1) | `knowledge_distillation` | `VERIFIED` |
| `ki_self_20260905_04` | Dual-Lens Cognitive Partitioning & Multimedia Transcript Distillation | `developer_experience/architecture` | `VERIFIED` |
| `ki_self_20260905_03` | Skill Knowledge Graph Parser & ASCII Single-Pipe Card Formatting | `developer_experience/skills` | `VERIFIED` |
| `ki_20260821_05` | Cross-Brain Knowledge Distillation via TF-IDF | `memory_and_epistemics` | `VERIFIED` |
| `ki_self_20260903_02` | Skill Knowledge Graph Catalog Summary & Match Key Standardization | `agent_orchestration/skills` | `VERIFIED` |
| `ki_self_20260922_03` | Strict Directed Graph Reachability & YAML Frontmatter Precedence in Skill Knowledge Graphs | `agent_orchestration/skills` | `VERIFIED` |
