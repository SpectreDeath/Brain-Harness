# Brain Harness Kernel, IoC Seam Auditor, Slotted Models & Shift-Left Security Harness (`harness-kernel-plugin-dev`)

## Mission

Audit Brain Harness ServiceKey IoC DAG seams and AST documentation mirrors, enforce slotted/frozen dataclass architectures, and run adversarial and shift-left pre-commit security gates.

## Use Cases

- **Use Case 1:** Audit IoC ServiceKey DAG topology, adversarial entrypoint parameter fuzzing, and AST doc mirroring across plugins.
- **Use Case 2:** Enforce slotted frozen dataclasses and intercept secrets or SAST flaws via pre-commit security gates.

## Out of Scope

- Do NOT use for Legacy monolith decomposition <= 200 lines (use harness-arch-modernizer)
- Do NOT use for Evolutionary benchmark calibration across harness rollouts (use harness-self-evolution)

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-kernel-plugin-dev_20dd44ab` |
| Graph Source | `cluster_01_plugin_seam_and_mirror_auditor (cohesion=0.10, bridges=25)` |
| ICM Form | `system_map` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-kernel-plugin-dev validate
harness dock run harness-kernel-plugin-dev audit-docs
harness dock run harness-kernel-plugin-dev icm-audit
harness dock run harness-kernel-plugin-dev icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `plugin-seam-and-mirror-auditor` | [SKILL.md](.agents/skills/plugin-seam-and-mirror-auditor/SKILL.md) | [CARD.md](.agents/skills/plugin-seam-and-mirror-auditor/CARD.md) |
| `adversarial-agent-verifier` | [SKILL.md](.agents/skills/adversarial-agent-verifier/SKILL.md) | [CARD.md](.agents/skills/adversarial-agent-verifier/CARD.md) |
| `python-dataclass-architect` | [SKILL.md](.agents/skills/python-dataclass-architect/SKILL.md) | [CARD.md](.agents/skills/python-dataclass-architect/CARD.md) |
| `pre-commit-security-guard` | [SKILL.md](.agents/skills/pre-commit-security-guard/SKILL.md) | [CARD.md](.agents/skills/pre-commit-security-guard/CARD.md) |
| `crafting-skills` | [SKILL.md](.agents/skills/crafting-skills/SKILL.md) | [CARD.md](.agents/skills/crafting-skills/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki-kernel-plugin-ioc-seam-and-shift-left-gate` | Spawn Learning: software_engineering (kernel-plugin-dev-1) | `software_engineering` | `VERIFIED` |
| `ki_self_20260914_01` | Skill-to-IoC Micro-Kernel Seam Elevation Lifecycle | `developer_experience/architecture` | `VERIFIED` |
| `ki_audit_20260915_01` | Micro-Kernel IoC Topo-Sort & Domain-Partitioned Plugin Synthesis | `security_and_forensics` | `VERIFIED` |
| `ki_self_20260909_03` | Plugin Module Singleton & IoC Container Dynamic Loader Invariant | `agent_orchestration` | `VERIFIED` |
| `ki_self_20260924_02` | Dual-Silo CLI Consolidation, Slotted Domain Engine Architecture, and IoC Service Elevation (discovery-index-scout) | `data_engineering` | `VERIFIED` |
| `ki_self_20260828_03` | Inspect-Before-Edit Seam QA & Adversarial Diff Verification | `agent_orchestration` | `VERIFIED` |
