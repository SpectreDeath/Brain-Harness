# AST Docs-as-Code, Diataxis & Architecture Diagrams Harness (`harness-docs-architect`)

## Mission

Synchronize live code AST symbols with developer docs, enforce Diataxis and OpenAPI/MDX link integrity, and generate validated Python Diagrams-as-Code topologies.

## Use Cases

- **Use Case 1:** Audit codebase AST drift against markdown references and lint Diataxis, OpenAPI, and MDX documentation suites.
- **Use Case 2:** Validate and render deterministic Python Diagrams-as-Code architecture topologies.

## Out of Scope

- Do NOT use for Rule 11 AGENTS.md prompt token trimming (use harness-context-economizer)
- Do NOT use for Monolith code refactoring or characterization test extraction (use harness-arch-modernizer)

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-docs-architect_64c9e3d2` |
| Graph Source | `cluster_04_external_repo_bridge_forge (cohesion=0.10, bridges=20)` |
| ICM Form | `system_map` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-docs-architect validate
harness dock run harness-docs-architect audit-docs
harness dock run harness-docs-architect icm-audit
harness dock run harness-docs-architect icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `developer-docs-architect` | [SKILL.md](.agents/skills/developer-docs-architect/SKILL.md) | [CARD.md](.agents/skills/developer-docs-architect/CARD.md) |
| `repo-doc-synchronizer` | [SKILL.md](.agents/skills/repo-doc-synchronizer/SKILL.md) | [CARD.md](.agents/skills/repo-doc-synchronizer/CARD.md) |
| `hf-doc-builder-architect` | [SKILL.md](.agents/skills/hf-doc-builder-architect/SKILL.md) | [CARD.md](.agents/skills/hf-doc-builder-architect/CARD.md) |
| `python-diagrams-architect` | [SKILL.md](.agents/skills/python-diagrams-architect/SKILL.md) | [CARD.md](.agents/skills/python-diagrams-architect/CARD.md) |
| `crafting-skills` | [SKILL.md](.agents/skills/crafting-skills/SKILL.md) | [CARD.md](.agents/skills/crafting-skills/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki_20260913_pr_lens_eli5_pedagogy` | Progressive Disclosure Diagram Generation Pedagogy (ELI5) | `agent_orchestration` | `VERIFIED` |
| `ki_self_20260914_02` | Diátaxis 4-Quadrant Docs-as-Code Synchronization Pipeline | `developer_experience/documentation` | `VERIFIED` |
| `ki_hira_python_system_design_diagrams` | Diagram-as-Code for Cloud Architecture: Provider Node Hierarchies, Context Canvases, Fan-Out Grouping, Nested Clusters, and Typed Edge Protocols | `developer_experience/architecture` | `VERIFIED` |
| `ki_hf_doc_anchor_graph_integrity` | Deterministic Markdown Anchor Graph & Cross-Reference Link Verification | `developer_experience` | `VERIFIED` |
| `ki_20260821_04` | Epistemic Habit — Skill SKILL.md as Design Contract | `developer_experience` | `VERIFIED` |
| `ki_self_20261014_02` | Markdown Document Structural Formatting and Unified Unordered List Hygiene | `developer_experience/documentation` | `VERIFIED` |
