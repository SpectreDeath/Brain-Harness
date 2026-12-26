---
schema: "harness_card/1"
name: "harness-self-evolution"
domain: "agent_orchestration"
icm_form: "pipeline"
version: "1.0.0"
cli: ".agents/skills/harness-compass/scripts/evo_cli.py"
capabilities: ["compass_evolution", "five_part_diagnostics", "endogenous_reflection", "pareto_candidate_scoring", "external_alternates_rollback_safety", "grove_revision_gate"]
requires_ports: ["eval_report/1", "json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1", "envelope/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-context-economizer", "harness-swarm-orchestrator"]
invariants: ["Pareto Non-Regression", "Reviewed Promotion"]
---

```ascii
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-self-evolution                                                                                                                                                                            │
│ Category: agent_orchestration                                                                                                                                                                            │
│ Version: 1.0.0                                                                                                                                                                                           │
│ Invocation: python .agents/skills/harness-compass/scripts/evo_cli.py                                                                                                                                     │
│ Triggers: "evolution", "compass", "reflection", "diagnostics", "self-improvement", "pareto"                                                                                                              │
│ Requires: "eval_report/1", "json/any"                                                                                                                                                                    │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1", "envelope/1"                                                                                                                                  │
│ Target: Evaluate and evolve Brain Harness architecture via 5-part harness diagnostics, 4-gate behavioral pipelines, HarnessCompass + R3 evolutionary loops, and endogenous report/trajectory reflection. │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Brain Harness Self-Evolution, Compass Benchmarking, 4-Gate Telemetry & Reflection Harness (`harness-self-evolution`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Evaluate and evolve Brain Harness architecture via 5-part harness diagnostics, 4-gate behavioral pipelines, HarnessCompass + R3 evolutionary loops, and endogenous report/trajectory reflection.
- **Epistemic Stance:** Constrained Pareto evolution: only propose architectural mutations that improve multi-axis utility without regressing safety invariants.
- **ICM Form:** `pipeline` | **Core Package:** `evo_core`

### Use Cases

- **Use Case 1:** Audit 5-part agent harness architectures and 4-gate behavioral pipelines with continuous drift telemetry.
- **Use Case 2:** Execute HarnessCompass + R3 constrained evolution and endogenous reflection over Harness reports and logs.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Diagnose Baseline** | Evaluate 5-part harness health across execution trajectories | `baseline_diag` | All 5 diagnostic dimensions scored |
| **Stage 2: Run R3 Reflection** | Analyze failures and identify constrained evolution candidates | `reflection_notes` | Root causes grounded in trajectory metrics |
| **Stage 3: Pareto Gate** | Filter evolution proposals across safety vs capability trade-offs | `pareto_front` | No safety regressions accepted |
| **Stage 4: Export Evolution KG** | Emit pipeline_report/1 and kg_triples/1 | `kg_triples/1` | Evolution lineage triples sealed |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/harness-compass/scripts/evo_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/evo_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `diagnose-harness` | `python .agents/skills/harness-compass/scripts/evo_cli.py diagnose-harness` | Audit a materialized harness directory against 5-part & 4-gate invariants. |
| `eval-compass` | `python .agents/skills/harness-compass/scripts/evo_cli.py eval-compass` | Evaluate evolutionary mutations under HarnessCompass & R3 veto gates. |
| `reflect` | `python .agents/skills/harness-compass/scripts/evo_cli.py reflect` | Extract recurring failure motifs and stage non-auto-adopted proposal drafts. |
| `inspect-bundle` | `python .agents/skills/harness-compass/scripts/evo_cli.py inspect-bundle` | Verify bundle/2 schema, digest, and facet integrity. |
| `kg-export` | `python .agents/skills/harness-compass/scripts/evo_cli.py kg-export` | Export bundle/2 facts as typed kg_triples/1 records. |
| `run-pipeline` | `python .agents/skills/harness-compass/scripts/evo_cli.py run-pipeline` | Run the end-to-end self-evolution pipeline. |
| `meta-promote` | `python .agents/skills/harness-compass/scripts/evo_cli.py meta-promote` | Evaluate a candidate vs incumbent harness under the Meta-Harness blended score and leakage guard. |
| `repair-toolcall` | `python .agents/skills/harness-compass/scripts/evo_cli.py repair-toolcall` | Deterministically repair markdown-fenced, trailing-comma, or truncated tool-call JSON. |
| `index-history` | `python .agents/skills/harness-compass/scripts/evo_cli.py index-history` | Index candidate harness code, scores, and execution trace clues on disk. |
| `fork-round` | `python .agents/skills/harness-compass/scripts/evo_cli.py fork-round` | Plan a Fork-and-Flush diversity round from lane scores, misses, and dead-end traps. |
| `check-traps` | `python .agents/skills/harness-compass/scripts/evo_cli.py check-traps` | Block retries of killed mechanisms unless why reason_died no longer holds is named. |
| `audit-rollback-safety` | `python .agents/skills/harness-compass/scripts/evo_cli.py audit-rollback-safety` | Verify external git alternates snapshot isolation and fsmonitor safety for evolution trials. |
| `grove-lesson` | `python .agents/skills/harness-compass/scripts/evo_cli.py grove-lesson` | Parse correction record(s) into inert, non-executable Grove lesson records (data only). |
| `grove-propose` | `python .agents/skills/harness-compass/scripts/evo_cli.py grove-propose` | Propose a tool-instruction revision from a prior revision snapshot and Grove lesson records. |
| `grove-ab-test` | `python .agents/skills/harness-compass/scripts/evo_cli.py grove-ab-test` | Evaluate a Grove revision proposal on unseen held-out examples gated on CI lower bound. |
| `grove-rollback` | `python .agents/skills/harness-compass/scripts/evo_cli.py grove-rollback` | Roll back an active Grove tool-instruction revision to its prior snapshot. |
| `grove-cycle` | `python .agents/skills/harness-compass/scripts/evo_cli.py grove-cycle` | Run an end-to-end Grove cycle (lesson -> proposal -> CI A/B gate -> rollback/ship -> KG triples). |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse harness-self-evolution triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit harness-self-evolution triples with SHACL-AF / PROV-O ontology policies |

## Anti-Patterns

- **Do NOT use for `worktree_swarm_consensus`** — Multi-bot desk turn queues and Borda swarm deliberation belong to harness-swarm-orchestrator. (Delegate to `harness-swarm-orchestrator`)
- **Do NOT use for `token_budget_pruning`** — Prompt token pruning belongs to harness-context-economizer. (Delegate to `harness-context-economizer`)

## Mandatory Invariants Checklist

- [ ] **Pareto Non-Regression**: Reject candidate evolutions that regress safety or latency gates.
- [ ] **Reviewed Promotion**: Stage proposals externally; never self-modify Brain Harness code unreviewed.

## Declared Limitations & De-Scopes

- **Grove scorecard promotion gate (`evaluate_grove_scorecard_gate`, `run_grove_cycle`)**: gates promotion strictly on a verified capability-contract scorecard (`ci_lower > pass_threshold`; tie or lower-bound-not-above-threshold = no promotion). When optional `fleet_scope_score` (`fsco:`) is supplied, a capability with a `scope_violation`, no discriminating case (`unmeasured`), stale/unknown/incomplete/blocked scope status, or `below_min_cases`/`below_threshold` cannot ship (`ship: false`, `decision: no_ship_scope_<status>`). Missing/partial scorecard cost (`cost_status != complete`) keeps the interval verdict but blocks promotion (`ship: false`, `decision: no_ship_cost_unknown`, `promotion_eligible: false`; missing cost stays `null`/`unknown`, never `0`). Missing contract reads `contract_status: unknown` (`ship: false`, `absence_claimable: false`); missing scorecard reads `incomplete` (`ship: false`, `absence_claimable: false`); forged/re-sealed scorecards and cross-capability swaps fail closed. Unkeyed SHA-256 seals (`capc:`, `caps:`, `fsco:`, `ev:`, `evob:`) provide tamper-evidence against accidental edits and inconsistent re-seals, not keyed cryptographic authentication; contract and case-record provenance are out of scope. Near-duplicate held-out leakage uses Jaccard >= 0.80 when `content_tokens` are supplied on both sides and is declared undetectable over opaque hashes only. Unwired capability-contract surfaces (de-scoped in writing): `dag_runner`, `kuku_mcp_gateway`, `model_gateway`, `step_budget_governor`, `budget_ledger`, `steering_inbox`, `destructive_guard`, `permission_sandbox`, `corpus_to_skill_compiler`, `memory_promotion_gate`.
