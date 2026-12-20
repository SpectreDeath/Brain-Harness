---
schema: "harness_card/1"
name: "harness-swarm-orchestrator"
domain: "agent_orchestration"
icm_form: "context_map"
version: "1.0.0"
cli: ".agents/skills/orca-orchestrator/scripts/swarm_cli.py"
capabilities: ["worktree_swarm_consensus", "serial_turn_scheduling", "borda_payoff_voting", "ann_textual_backprop", "byzantine_fault_tolerance"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-agent-reliability", "harness-reverse-engineering"]
invariants: ["Bounded Hop Depth", "Isolated Worktrees"]
---

```ascii
┌─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-swarm-orchestrator                                                                                                                           │
│ Category: agent_orchestration                                                                                                                               │
│ Version: 1.0.0                                                                                                                                              │
│ Invocation: python .agents/skills/orca-orchestrator/scripts/swarm_cli.py                                                                                    │
│ Triggers: "swarm", "orchestration", "orca", "consensus", "byzantine", "scheduling", "dag"                                                                   │
│ Requires: "json/any"                                                                                                                                        │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1"                                                                                                   │
│ Target: Coordinate supervised parallel agent worktrees, serial multi-bot turn queues, game-theoretic consensus voting, and ANN textual DAG backpropagation. │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Multi-Agent Swarm, Orca & Consensus Deliberation Harness (`harness-swarm-orchestrator`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Coordinate supervised parallel agent worktrees, serial multi-bot turn queues, game-theoretic consensus voting, and ANN textual DAG backpropagation.
- **Epistemic Stance:** Isolation + game-theoretic consensus: keep concurrent workers in isolated worktrees/queues and settle conflicting outputs via Borda/payoff rules.
- **ICM Form:** `context_map` | **Core Package:** `swarm_core`

### Use Cases

- **Use Case 1:** Coordinate multi-bot turn leases with hop-depth bounds and verify Orca threaded FIFO worker settlements.
- **Use Case 2:** Resolve game-theoretic payoff matrices and textual backpropagation updates over team boundary contracts.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Schedule Queues** | Partition parallel tasks with bounded hop-depth and serial turn queues | `schedule_plan` | Zero hop-depth overflows or queue deadlocks |
| **Stage 2: Deliberate & Vote** | Aggregate multi-agent proposals via Borda / game-theoretic consensus | `consensus_verdict` | Winning candidate verified against Byzantine anomalies |
| **Stage 3: Backprop Feedback** | Propagate textual error signals back across DAG worker nodes | `backprop_updates` | Feedback traces attributed per worker node |
| **Stage 4: Export Swarm KG** | Emit pipeline_report/1 and kg_triples/1 | `kg_triples/1` | Swarm coordination DAG sealed |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/orca-orchestrator/scripts/swarm_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/swarm_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `schedule-turns` | `python .agents/skills/orca-orchestrator/scripts/swarm_cli.py schedule-turns` | Verify multi-bot turn leases, hop-depth bounds & Orca FIFO thread settlement. |
| `vote-consensus` | `python .agents/skills/orca-orchestrator/scripts/swarm_cli.py vote-consensus` | Compute Borda, Condorcet & Plurality winners from ranked swarm ballots. |
| `vote-independent` | `python .agents/skills/orca-orchestrator/scripts/swarm_cli.py vote-independent` | Collapse correlated same-provider model voters into one effective voice before Borda/Condorcet voting. |
| `backprop-dag` | `python .agents/skills/orca-orchestrator/scripts/swarm_cli.py backprop-dag` | Propagate textual failure gradients backwards across an agent DAG with momentum. |
| `inspect-bundle` | `python .agents/skills/orca-orchestrator/scripts/swarm_cli.py inspect-bundle` | Verify bundle/2 schema, digest, and facet integrity. |
| `kg-export` | `python .agents/skills/orca-orchestrator/scripts/swarm_cli.py kg-export` | Export bundle/2 facts as typed kg_triples/1 records. |
| `run-pipeline` | `python .agents/skills/orca-orchestrator/scripts/swarm_cli.py run-pipeline` | Run the end-to-end swarm orchestration pipeline. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse harness-swarm-orchestrator triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit harness-swarm-orchestrator triples with SHACL-AF / PROV-O ontology policies |

## Anti-Patterns

- **Do NOT use for `reliability_calibration`** — Single-agent ECE/Brier calibration and 3-layer uncertainty evaluation belong to harness-agent-reliability. (Delegate to `harness-agent-reliability`)
- **Do NOT use for `binary_disassembly`** — Static binary disassembly and K8s RBAC belong to specialized harnesses. (Delegate to `harness-reverse-engineering`)

## Mandatory Invariants Checklist

- [ ] **Bounded Hop Depth**: Agent delegation chains must enforce finite hop depth and FIFO fairness.
- [ ] **Isolated Worktrees**: Parallel editors never share mutable working trees simultaneously.
