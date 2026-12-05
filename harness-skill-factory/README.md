# Skill Authoring & Statistical Assurance Harness (`harness-skill-factory`)

## Mission

Design, scaffold, and statistically assure new deep-module agent skills before proposing admission into Prime.

## Use Cases

- **Use Case 1:** Author new SKILL.md and companion CARD.md artifacts through staged ICM contracts and Wilson CI checks.
- **Use Case 2:** Validate existing skill frontmatter budgets and negative boundaries prior to PR review.

## Out of Scope

- Do NOT use for External repository reverse engineering or database schema migrations
- Do NOT use for Unreviewed silent edits to Prime .agents/skills/

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-skill-factory_b103c5be` |
| Graph Source | `cluster_05_deep_skill_forge (cohesion=0.11, bridges=15)` |
| ICM Form | `pipeline` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-skill-factory validate
harness dock run harness-skill-factory audit-docs
harness dock run harness-skill-factory icm-audit
harness dock run harness-skill-factory icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `crafting-skills` | [SKILL.md](.agents/skills/crafting-skills/SKILL.md) | [CARD.md](.agents/skills/crafting-skills/CARD.md) |
| `agent-skills-architect` | [SKILL.md](.agents/skills/agent-skills-architect/SKILL.md) | [CARD.md](.agents/skills/agent-skills-architect/CARD.md) |
| `skill-eval-assurance-runner` | [SKILL.md](.agents/skills/skill-eval-assurance-runner/SKILL.md) | [CARD.md](.agents/skills/skill-eval-assurance-runner/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki_google_agent_skills_enterprise_evals` | Google Enterprise Agent Skills: Continuous Evals & Product Governance | `agent_orchestration` | `VERIFIED` |
| `ki_self_20260910_02` | Dual-Tier Skill Prompt Budgeting & Zero-Fork Configuration Governance | `context_engineering` | `VERIFIED` |
| `ki_self_20260903_02` | Skill Knowledge Graph Catalog Summary & Match Key Standardization | `agent_orchestration/skills` | `VERIFIED` |
| `ki_self_20260905_03` | Skill Knowledge Graph Parser & ASCII Single-Pipe Card Formatting | `developer_experience/skills` | `VERIFIED` |
| `ki_self_20260922_03` | Strict Directed Graph Reachability & YAML Frontmatter Precedence in Skill Knowledge Graphs | `agent_orchestration/skills` | `VERIFIED` |
| `ki_self_20260917_02` | Three-Layer LLM Evaluation Architecture, Golden Regression Suites, and Paired T-Test Significance Gating | `agent_orchestration` | `VERIFIED` |
