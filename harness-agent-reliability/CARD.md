---
schema: "harness_card/1"
name: "harness-agent-reliability"
domain: "agent_orchestration"
icm_form: "pipeline"
version: "1.0.0"
cli: ".agents/skills/agentic-reliability-harness/scripts/rel_cli.py"
capabilities: ["reliability_calibration", "uncertainty_auditing", "paired_ttest_eval", "ece_brier_scoring", "agent_release_gates", "strict_retry_error_taxonomy", "fail_closed_safety_refusal"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1", "eval_report/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-context-economizer", "harness-swarm-orchestrator"]
invariants: ["Statistical Grounding", "No Target Mutation"]
---

```ascii
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-agent-reliability                                                                                                                                                         │
│ Category: agent_orchestration                                                                                                                                                            │
│ Version: 1.0.0                                                                                                                                                                           │
│ Invocation: python .agents/skills/agentic-reliability-harness/scripts/rel_cli.py                                                                                                         │
│ Triggers: "reliability", "calibration", "uncertainty", "ece", "brier", "t-test", "benchmark"                                                                                             │
│ Requires: "json/any"                                                                                                                                                                     │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1", "eval_report/1"                                                                                                               │
│ Target: Evaluate, calibrate, and harden autonomous coding harnesses using 5-part reliability scoring, 3-layer LLM eval gates, T0-T4 staging calibration, and entropy uncertainty bounds. │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Agent Harness Reliability, Calibration & Uncertainty Harness (`harness-agent-reliability`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Evaluate, calibrate, and harden autonomous coding harnesses using 5-part reliability scoring, 3-layer LLM eval gates, T0-T4 staging calibration, and entropy uncertainty bounds.
- **Epistemic Stance:** Confidence-calibrated reliability: compute Expected Calibration Error (ECE), Brier score, and paired statistical tests before releasing harness changes.
- **ICM Form:** `pipeline` | **Core Package:** `rel_core`

### Use Cases

- **Use Case 1:** Audit agent harnesses across the Five Evaluation Levels, 4-gate behavioral checks, and T4 staging calibration simulations.
- **Use Case 2:** Execute 3-layer LLM eval pipelines and semantic/logit-entropy interception checks before production deployment.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Collect Traces** | Load calibration and regression suites | `calibration_dataset` | Dataset schema verified under bounds |
| **Stage 2: Audit Uncertainty** | Measure predictive entropy, ECE, and Brier calibration | `uncertainty_report` | Calibration metrics finite and bounded |
| **Stage 3: Statistical Gate** | Run paired t-test comparing baseline vs candidate | `ttest_verdict` | Statistical significance verdict recorded |
| **Stage 4: Package & Export** | Seal reliability bundle/2 and kg_triples/1 | `pipeline_report/1` | Bundle checksum and KG triples verified |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/agentic-reliability-harness/scripts/rel_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/rel_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `calibrate` | `python .agents/skills/agentic-reliability-harness/scripts/rel_cli.py calibrate` | Compute ECE, Brier decomposition & selectivity curve from probabilities and labels. |
| `audit-uncertainty` | `python .agents/skills/agentic-reliability-harness/scripts/rel_cli.py audit-uncertainty` | Run 3-layer logit/semantic/hedge uncertainty interception. |
| `paired-ttest` | `python .agents/skills/agentic-reliability-harness/scripts/rel_cli.py paired-ttest` | Run paired t-test regression gating between baseline and candidate golden scores. |
| `aa-keep-gate` | `python .agents/skills/agentic-reliability-harness/scripts/rel_cli.py aa-keep-gate` | Gate candidate promotion using an A/A-calibrated noise floor, unanimity, and fresh confirmation. |
| `audit-independence` | `python .agents/skills/agentic-reliability-harness/scripts/rel_cli.py audit-independence` | Audit verifier independence classes, provider correlation, artifact digests & result confirmation status. |
| `inspect-bundle` | `python .agents/skills/agentic-reliability-harness/scripts/rel_cli.py inspect-bundle` | Verify bundle/2 schema, digest, and facet integrity. |
| `kg-export` | `python .agents/skills/agentic-reliability-harness/scripts/rel_cli.py kg-export` | Export bundle/2 facts as typed kg_triples/1 records. |
| `run-pipeline` | `python .agents/skills/agentic-reliability-harness/scripts/rel_cli.py run-pipeline` | Run the end-to-end reliability, calibration & uncertainty pipeline. |
| `classify-retry` | `python .agents/skills/agentic-reliability-harness/scripts/rel_cli.py classify-retry` | Classify error/refusal retry eligibility and enforce fail-closed safety refusal rules. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse harness-agent-reliability triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit harness-agent-reliability triples with SHACL-AF / PROV-O ontology policies |

## Anti-Patterns

- **Do NOT use for `token_budget_pruning`** — AGENTS.md line-count and prompt token pruning belong to harness-context-economizer. (Delegate to `harness-context-economizer`)
- **Do NOT use for `worktree_swarm_consensus`** — Parallel multi-agent worktree orchestration and payoff voting belong to harness-swarm-orchestrator. (Delegate to `harness-swarm-orchestrator`)

## Mandatory Invariants Checklist

- [ ] **Statistical Grounding**: Never declare reliability improvement without ECE/Brier metrics and paired comparison.
- [ ] **No Target Mutation**: Evaluation pipelines operate read-only against fixtures without editing Brain Harness.
