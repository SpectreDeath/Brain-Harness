# Multi-Agent Swarm, Orca & Consensus Deliberation Harness (`harness-swarm-orchestrator`)

## Mission

Coordinate supervised parallel agent worktrees, serial multi-bot turn queues, game-theoretic consensus voting, and ANN textual DAG backpropagation.

## Use Cases

- **Use Case 1:** Coordinate multi-bot turn leases with hop-depth bounds and verify Orca threaded FIFO worker settlements.
- **Use Case 2:** Resolve game-theoretic payoff matrices and textual backpropagation updates over team boundary contracts.

## Out of Scope

- Do NOT use for Single-agent calibration or 3-layer uncertainty logprobs evaluation (use harness-agent-reliability)
- Do NOT use for Static binary disassembly or Kubernetes RBAC manifest remediation

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-swarm-orchestrator_e8243063` |
| Graph Source | `cluster_03_agent_harness_architect (cohesion=0.10, bridges=12)` |
| ICM Form | `context_map` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-swarm-orchestrator validate
harness dock run harness-swarm-orchestrator audit-docs
harness dock run harness-swarm-orchestrator icm-audit
harness dock run harness-swarm-orchestrator icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `orca-orchestrator` | [SKILL.md](.agents/skills/orca-orchestrator/SKILL.md) | [CARD.md](.agents/skills/orca-orchestrator/CARD.md) |
| `swarm-reflection-optimizer` | [SKILL.md](.agents/skills/swarm-reflection-optimizer/SKILL.md) | [CARD.md](.agents/skills/swarm-reflection-optimizer/CARD.md) |
| `game-theoretic-swarm-deliberator` | [SKILL.md](.agents/skills/game-theoretic-swarm-deliberator/SKILL.md) | [CARD.md](.agents/skills/game-theoretic-swarm-deliberator/CARD.md) |
| `multi-bot-desk-orchestrator` | [SKILL.md](.agents/skills/multi-bot-desk-orchestrator/SKILL.md) | [CARD.md](.agents/skills/multi-bot-desk-orchestrator/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki_20260831_strategify_04` | Multi-Persona LLM Swarm Orchestration with Game-Theoretic Voting | `agent_orchestration` | `VERIFIED` |
| `ki_self_20260831_01` | Formal Social Choice Aggregation for Multi-Persona Agent Swarms | `agent_orchestration` | `VERIFIED` |
| `ki_20260831_sme_02` | Agentic Neural Network (ANN) Textual Backpropagation & Momentum Smoothing | `agent_orchestration` | `VERIFIED` |
| `ki_20260830_claude_02` | Aspect-Oriented Multi-Agent Review Swarm | `agent_orchestration` | `VERIFIED` |
| `ki_20260831_openclaw_03` | A2A (Agent-to-Agent) Multi-Agent Swarm Federation Protocol | `agent_orchestration` | `VERIFIED` |
| `ki_self_20260904_scratch_02` | Swarm Execution Composite Thread Keying & Session Manager Interface Contracts | `agent_orchestration` | `VERIFIED` |
