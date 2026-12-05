# Agent Harness Reliability, Calibration & Uncertainty Harness (`harness-agent-reliability`)

## Mission

Evaluate, calibrate, and harden autonomous coding harnesses using 5-part reliability scoring, 3-layer LLM eval gates, T0-T4 staging calibration, and entropy uncertainty bounds.

## Use Cases

- **Use Case 1:** Audit agent harnesses across the Five Evaluation Levels, 4-gate behavioral checks, and T4 staging calibration simulations.
- **Use Case 2:** Execute 3-layer LLM eval pipelines and semantic/logit-entropy interception checks before production deployment.

## Out of Scope

- Do NOT use for AGENTS.md line-count or Skill Catalog token trimming (use harness-context-economizer)
- Do NOT use for Parallel multi-agent worktree orchestration or payoff consensus voting (use harness-swarm-orchestrator)

## Lineage

| Field | Value |
|---|---|
| Prime Commit | `c1fa37b` |
| Spawn ID | `spawn_harness-agent-reliability_ce8fdeca` |
| Graph Source | `cluster_03_agent_harness_architect (cohesion=0.10, bridges=15)` |
| ICM Form | `pipeline` |

## Quick Start

Run from this harness directory (or via Prime's `.venv\Scripts\harness.exe` if not on PATH):

```powershell
harness dock inspect .
harness dock run harness-agent-reliability validate
harness dock run harness-agent-reliability audit-docs
harness dock run harness-agent-reliability icm-audit
harness dock run harness-agent-reliability icm-links
harness icm audit .
harness icm links .
```

Without an activated venv, standalone doc verification also runs directly via `python _tools/audit_docs.py`.

Deep references: [CONTEXT.md](CONTEXT.md), [Architecture](docs/ARCHITECTURE.md), [CLI Reference](docs/CLI_REFERENCE.md), [Worked Use Cases](docs/USE_CASES.md), [Graph Provenance](docs/PROVENANCE.md), [Operations Runbook](docs/RUNBOOK.md).

## Skills

| Skill | Spec | Companion Card |
|---|---|---|
| `icm-workspace-architect` | [SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md) | [CARD.md](.agents/skills/icm-workspace-architect/CARD.md) |
| `agentic-reliability-harness` | [SKILL.md](.agents/skills/agentic-reliability-harness/SKILL.md) | [CARD.md](.agents/skills/agentic-reliability-harness/CARD.md) |
| `self-evaluating-ai-pipeline` | [SKILL.md](.agents/skills/self-evaluating-ai-pipeline/SKILL.md) | [CARD.md](.agents/skills/self-evaluating-ai-pipeline/CARD.md) |
| `coding-harness-calibrator` | [SKILL.md](.agents/skills/coding-harness-calibrator/SKILL.md) | [CARD.md](.agents/skills/coding-harness-calibrator/CARD.md) |
| `uncertainty-aware-ai-architect` | [SKILL.md](.agents/skills/uncertainty-aware-ai-architect/SKILL.md) | [CARD.md](.agents/skills/uncertainty-aware-ai-architect/CARD.md) |
| `epistemic-memory-lifecycle` | [SKILL.md](.agents/skills/epistemic-memory-lifecycle/SKILL.md) | [CARD.md](.agents/skills/epistemic-memory-lifecycle/CARD.md) |

## Seeded Knowledge Items

| KI ID | Title | Domain | Isnad |
|---|---|---|---|
| `ki_vudathala_agentic_reliability_harness` | Agentic AI Reliability Testing Harness: Asymmetric Trust Boundaries, Five Structural Evaluation Levels, PEP Gateways, Behavioral Invariants, and Three-State Release Gates | `developer_experience/architecture` | `VERIFIED` |
| `ki_google_research_uq_benchmark_2019_calibration_shift` | Google Research UQ Benchmark 2019: Predictive Uncertainty Under Dataset Shift, Brier Decomposition & Confidence-Threshold Coverage | `agent_orchestration` | `VERIFIED` |
| `ki-harnesscompass-evolution` | HarnessCompass: Guiding Automatic Harness Evolution toward Generalizable and Effective Agent Harnesses | `agent_orchestration` | `VERIFIED` |
| `ki_njoku_uncertainty_aware_systems` | Deterministic 3-Layer Uncertainty Interception & Overconfidence Mitigation | `agent_orchestration` | `VERIFIED` |
| `ki_self_20260917_01` | Five-Part Agent Harness Architecture and Four-Mechanism Reliability Invariant | `agent_orchestration` | `VERIFIED` |
| `ki_self_20260917_02` | Three-Layer LLM Evaluation Architecture, Golden Regression Suites, and Paired T-Test Significance Gating | `agent_orchestration` | `VERIFIED` |
