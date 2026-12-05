# Brain Harness Self-Evolution, Compass Benchmarking, 4-Gate Telemetry & Reflection Harness (`harness-self-evolution`)

## Mission

Evaluate and evolve Brain Harness architecture via 5-part harness diagnostics, 4-gate behavioral pipelines, HarnessCompass + R3 evolutionary loops, and endogenous report/trajectory reflection.

## Use Cases

- **Use Case 1:** Audit 5-part agent harness architectures and 4-gate behavioral pipelines with continuous drift telemetry.
- **Use Case 2:** Execute HarnessCompass + R3 constrained evolution and endogenous reflection over Harness reports and logs.

## Out of Scope

- Do NOT use for Multi-bot desk turn queues and Borda swarm deliberation (use harness-swarm-orchestrator)
- Do NOT use for Prompt token pruning and AGENTS.md line-budget linting (use harness-context-economizer)

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-self-evolution_6fd5ddd6` |
| Graph Source | `cluster_03_agent_harness_architect (cohesion=0.10, bridges=18)` |
| ICM Form | `pipeline` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-self-evolution validate
harness dock run harness-self-evolution audit-docs
harness dock run harness-self-evolution icm-audit
harness dock run harness-self-evolution icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `agent-harness-architect` | [SKILL.md](.agents/skills/agent-harness-architect/SKILL.md) | [CARD.md](.agents/skills/agent-harness-architect/CARD.md) |
| `ai-native-harness-engineer` | [SKILL.md](.agents/skills/ai-native-harness-engineer/SKILL.md) | [CARD.md](.agents/skills/ai-native-harness-engineer/CARD.md) |
| `harness-compass` | [SKILL.md](.agents/skills/harness-compass/SKILL.md) | [CARD.md](.agents/skills/harness-compass/CARD.md) |
| `harness-reflector` | [SKILL.md](.agents/skills/harness-reflector/SKILL.md) | [CARD.md](.agents/skills/harness-reflector/CARD.md) |
| `crafting-skills` | [SKILL.md](.agents/skills/crafting-skills/SKILL.md) | [CARD.md](.agents/skills/crafting-skills/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki-harnesscompass-evolution` | HarnessCompass: Guiding Automatic Harness Evolution toward Generalizable and Effective Agent Harnesses | `agent_orchestration` | `VERIFIED` |
| `ki-self-evolution-compass-r3-and-4gate-pipeline` | Spawn Learning: agent_orchestration (self-evolution-1) | `agent_orchestration` | `VERIFIED` |
| `ki_techwithrj_harness_engineering` | Harness Engineering for AI-Native Organizations: Four Behavioral Gates, Credential-Free MCP, and Continuous Drift Telemetry | `agent_orchestration` | `VERIFIED` |
| `ki_koos_typescript_harness_from_scratch` | Zero-Dependency AI Agent Harness Construction in TypeScript: Provider-Agnostic Loops, Workspace Jailing, Atomic Batch Budgets, and Seeded Failure Testing | `agent_orchestration` | `VERIFIED` |
| `ki-empirical-harness-calibration` | An Empirical Study of Harness Design for Coding Agents | `agent_orchestration` | `VERIFIED` |
| `ki-harness2-recursive-harnessing` | Recursive Agent Harnessing & Propose-Probe-Compose Architecture | `agent_orchestration/recursive_refinement` | `VERIFIED` |
