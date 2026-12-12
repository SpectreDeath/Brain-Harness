import json
import os
from pathlib import Path

harness_root = Path("d:/GitHub/projects/Brain Harness")
knowledge_root = harness_root / ".harness" / "knowledge"
skills_root = harness_root / ".agents" / "skills"

# 1. Write KIs
kis = [
    {
        "id": "ki_20260831_strategify_01",
        "title": "SubsystemRegistry & Modular Simulation Orchestration",
        "source_target": "D:\\GitHub\\projects\\Strategify",
        "detected_format": "python_simulation_harness",
        "timestamp": "2026-08-31T23:15:00Z",
        "isnad": {
            "decision_id": "dec_20260831_strategify_01",
            "claims": [
                {
                    "assertion": "SubsystemRegistry encapsulates the lifecycle, configuration, and strict deterministic stepping of 17 heterogeneous simulation subsystems, eliminating god-object coupling in agent-based models.",
                    "lineage": [
                        {
                            "node_type": "primary_code",
                            "uri": "strategify/sim/subsystem_registry.py#L1-L214",
                            "verified": True
                        },
                        {
                            "node_type": "primary_code",
                            "uri": "strategify/sim/model.py#L1-L350",
                            "verified": True
                        },
                        {
                            "node_type": "visual_brief",
                            "uri": "C:/Users/spectre/AppData/Local/Temp/data-topology-review-20260831-231500.html",
                            "verified": True
                        }
                    ]
                }
            ],
            "status": "VERIFIED"
        },
        "tags": [
            "simulation",
            "lifecycle",
            "subsystem_registry",
            "mesa",
            "abm",
            "strategify"
        ],
        "context": "SubsystemRegistry & Modular Simulation Orchestration",
        "distilled_learning": "# KI: SubsystemRegistry & Modular Simulation Orchestration\n\n## Operational Summary\nComplex Agent-Based Models (ABM) tend to accumulate disparate domain subsystems (trade, supply chain, coalitions, epidemiology, escalation, temporal dynamics, propaganda, logic bridges) directly inside the central model class, leading to severe coupling and flaky step sequences. Centralizing subsystem initialization and sequential execution into a dedicated `SubsystemRegistry` provides clean dependency injection, configurable feature flags, and deterministic step ordering without polluting the core simulation state."
    },
    {
        "id": "ki_20260831_strategify_02",
        "title": "Multi-Commodity Supply Chain Vulnerability & Shock Engine",
        "source_target": "D:\\GitHub\\projects\\Strategify",
        "detected_format": "python_simulation_harness",
        "timestamp": "2026-08-31T23:15:00Z",
        "isnad": {
            "decision_id": "dec_20260831_strategify_02",
            "claims": [
                {
                    "assertion": "SupplyChainEngine models multi-commodity flows across directed trade graphs, computes maritime chokepoint vulnerability via NetworkX betweenness centrality, and propagates dynamic economic penalties to StateActorAgents upon shock events.",
                    "lineage": [
                        {
                            "node_type": "primary_code",
                            "uri": "strategify/economics/supply_chain.py#L1-L409",
                            "verified": True
                        },
                        {
                            "node_type": "primary_code",
                            "uri": "strategify/economics/econometrics.py#L1-L150",
                            "verified": True
                        },
                        {
                            "node_type": "visual_brief",
                            "uri": "C:/Users/spectre/AppData/Local/Temp/repo-reader-20260831-231500.html",
                            "verified": True
                        }
                    ]
                }
            ],
            "status": "VERIFIED"
        },
        "tags": [
            "supply_chain",
            "betweenness_centrality",
            "chokepoints",
            "shocks",
            "networkx",
            "strategify"
        ],
        "context": "Multi-Commodity Supply Chain Vulnerability & Shock Engine",
        "distilled_learning": "# KI: Multi-Commodity Supply Chain Vulnerability & Shock Engine\n\n## Operational Summary\nGeopolitical economic modeling requires multi-commodity tracking (oil, gas, semiconductors, grain, rare earths) coupled with structural network topology. Tracking trade flows on a directed NetworkX graph allows computing betweenness centrality to isolate critical maritime chokepoints (Bosphorus, Hormuz, Malacca, Suez). Shock injections (embargoes, port closures, sanctions) dynamically increase commodity stress and apply cumulative economic penalties on target agents with gradual recovery loops."
    },
    {
        "id": "ki_20260831_strategify_03",
        "title": "Multilateral Alliance Hypergraph & Defense Treaty Modeling",
        "source_target": "D:\\GitHub\\projects\\Strategify",
        "detected_format": "python_simulation_harness",
        "timestamp": "2026-08-31T23:15:00Z",
        "isnad": {
            "decision_id": "dec_20260831_strategify_03",
            "claims": [
                {
                    "assertion": "MultilateralAllianceTracker models complex multi-state defense pacts and security coalitions as high-order N-ary hyperedges via HypergraphStore, computing Jaccard/overlap portfolio metrics and exporting bipartite graphs to GEXF XML.",
                    "lineage": [
                        {
                            "node_type": "primary_code",
                            "uri": "strategify/hypergraph/alliance.py#L1-L60",
                            "verified": True
                        },
                        {
                            "node_type": "visual_brief",
                            "uri": "C:/Users/spectre/AppData/Local/Temp/data-topology-review-20260831-231500.html",
                            "verified": True
                        }
                    ]
                }
            ],
            "status": "VERIFIED"
        },
        "tags": [
            "hypergraph",
            "alliances",
            "treaties",
            "jaccard_similarity",
            "gexf",
            "em_cubed",
            "strategify"
        ],
        "context": "Multilateral Alliance Hypergraph & Defense Treaty Modeling",
        "distilled_learning": "# KI: Multilateral Alliance Hypergraph & Defense Treaty Modeling\n\n## Operational Summary\nPairwise relational graphs fail to capture true multilateral defense agreements (e.g. NATO Article 5 or multilateral coalitions) where obligations bind 3+ nations simultaneously. Using N-ary hyperedges via `HypergraphStore` preserves the atomic coalition identity. Jaccard similarity and overlap coefficients across alliance portfolios quantify diplomatic alignment, while GEXF export enables bipartite graph visualization in Gephi."
    },
    {
        "id": "ki_20260831_strategify_04",
        "title": "Multi-Persona LLM Swarm Orchestration with Game-Theoretic Voting",
        "source_target": "D:\\GitHub\\projects\\Strategify",
        "detected_format": "python_simulation_harness",
        "timestamp": "2026-08-31T23:15:00Z",
        "isnad": {
            "decision_id": "dec_20260831_strategify_04",
            "claims": [
                {
                    "assertion": "StrategifySwarm coordinates specialized domain minister personas across live LLM providers (Ollama, OpenAI, Anthropic) or heuristic rule fallbacks, synthesizing consensus actions and deliberating payoff matrices via Borda count, majority, or unanimous voting rules.",
                    "lineage": [
                        {
                            "node_type": "primary_code",
                            "uri": "strategify/reasoning/swarm.py#L1-L293",
                            "verified": True
                        },
                        {
                            "node_type": "visual_brief",
                            "uri": "C:/Users/spectre/AppData/Local/Temp/repo-reader-20260831-231500.html",
                            "verified": True
                        }
                    ]
                }
            ],
            "status": "VERIFIED"
        },
        "tags": [
            "llm_swarm",
            "game_theory",
            "borda_count",
            "deliberation",
            "voting_rules",
            "strategify"
        ],
        "context": "Multi-Persona LLM Swarm Orchestration with Game-Theoretic Voting",
        "distilled_learning": "# KI: Multi-Persona LLM Swarm Orchestration with Game-Theoretic Voting\n\n## Operational Summary\nSingle-agent LLM prompts struggle to balance multi-domain strategic priorities (defense readiness, public health, economic preservation, diplomacy). Partitioning roles into specialized domain personas (Defense Minister, Chief Epidemiologist, Finance Minister, Diplomatic Envoy) with distinct priority weights allows parallel deliberation. Aggregating candidate payoff matrices via formal voting rules (Borda count rank weighting, weighted majority, unanimous consensus) produces resilient strategic decisions with graceful heuristic fallbacks when LLM APIs fail."
    },
    {
        "id": "ki_20260831_strategify_05",
        "title": "Web API Seam Decoupling via AnalysisRegistry & AgentStateAdapter",
        "source_target": "D:\\GitHub\\projects\\Strategify",
        "detected_format": "python_simulation_harness",
        "timestamp": "2026-08-31T23:15:00Z",
        "isnad": {
            "decision_id": "dec_20260831_strategify_05",
            "claims": [
                {
                    "assertion": "AnalysisRegistry and AgentStateAdapter decouple FastAPI route handlers from simulation internals, providing O(1) analysis dispatch and zero-latency GeoJSON FeatureCollection serialization for React-Leaflet live visualization.",
                    "lineage": [
                        {
                            "node_type": "primary_code",
                            "uri": "strategify/web/analysis_registry.py#L1-L136",
                            "verified": True
                        },
                        {
                            "node_type": "primary_code",
                            "uri": "strategify/web/agent_adapter.py#L1-L102",
                            "verified": True
                        },
                        {
                            "node_type": "primary_code",
                            "uri": "strategify/web/api.py#L1-L250",
                            "verified": True
                        }
                    ]
                }
            ],
            "status": "VERIFIED"
        },
        "tags": [
            "web_api",
            "fastapi",
            "geojson",
            "analysis_registry",
            "agent_adapter",
            "strategify"
        ],
        "context": "Web API Seam Decoupling via AnalysisRegistry & AgentStateAdapter",
        "distilled_learning": "# KI: Web API Seam Decoupling via AnalysisRegistry & AgentStateAdapter\n\n## Operational Summary\nCoupling simulation classes directly to web route endpoints produces brittle API contracts and serialization overhead. `AnalysisRegistry` maps query keys to isolated `BaseAnalysisHandler` instances (VAR, Granger causality, Louvain community detection, strategic risk assessment), while `AgentStateAdapter` standardizes agent state extraction and converts Shapely geometries into standard GeoJSON `FeatureCollection` dictionaries for React-Leaflet frontend rendering."
    },
    {
        "id": "ki_20260831_strategify_06",
        "title": "Epidemiology MCP Bridge & ODE Parameter Fitting Pipeline",
        "source_target": "D:\\GitHub\\projects\\Strategify",
        "detected_format": "python_simulation_harness",
        "timestamp": "2026-08-31T23:15:00Z",
        "isnad": {
            "decision_id": "dec_20260831_strategify_06",
            "claims": [
                {
                    "assertion": "EpidemiologyMCPBridge exposes federal data sources (CDC SODA, NIH RePORTER, RxNorm), SEIR ODE parameter estimation, and PettingZoo RL benchmarks through a stateless Model Context Protocol (MCP) server compliant with spec version 2026-07-28.",
                    "lineage": [
                        {
                            "node_type": "primary_code",
                            "uri": "strategify/plugins/mcp_bridge.py#L1-L210",
                            "verified": True
                        },
                        {
                            "node_type": "primary_code",
                            "uri": "strategify/osint/pipeline_integration.py#L1-L120",
                            "verified": True
                        }
                    ]
                }
            ],
            "status": "VERIFIED"
        },
        "tags": [
            "mcp",
            "epidemiology",
            "cdc_soda",
            "nih_reporter",
            "rxnorm",
            "ode_fitting",
            "strategify"
        ],
        "context": "Epidemiology MCP Bridge & ODE Parameter Fitting Pipeline",
        "distilled_learning": "# KI: Epidemiology MCP Bridge & ODE Parameter Fitting Pipeline\n\n## Operational Summary\nConnecting external agent loops to scientific domain models requires stateless tool protocols. `EpidemiologyMCPBridge` exposes CDC Socrata dataset querying, NIH grant search, RxNorm drug concept resolution, and dynamic SoQL-to-ODE parameter fitting ($\beta, \gamma, R_0$) alongside PettingZoo RL environment stepping via MCP 2026-07-28 tool declarations."
    },
    {
        "id": "ki_20260831_strategify_07",
        "title": "Cross-Language Neuro-Symbolic Logic Bridges (SWI-Prolog & Clojure MCTS)",
        "source_target": "D:\\GitHub\\projects\\Strategify",
        "detected_format": "python_simulation_harness",
        "timestamp": "2026-08-31T23:15:00Z",
        "isnad": {
            "decision_id": "dec_20260831_strategify_07",
            "claims": [
                {
                    "assertion": "StrategicBridge drives SWI-Prolog traits logic for epistemic fact verification and evolutionary fitness, while ClojureBridge executes subprocess-based MCTS counterfactual timeline branching and utility calculations.",
                    "lineage": [
                        {
                            "node_type": "primary_code",
                            "uri": "strategify/logic/bridge.py#L1-L322",
                            "verified": True
                        },
                        {
                            "node_type": "primary_code",
                            "uri": "strategify/logic/clj.py#L1-L313",
                            "verified": True
                        }
                    ]
                }
            ],
            "status": "VERIFIED"
        },
        "tags": [
            "prolog",
            "pyswip",
            "clojure",
            "mcts",
            "neuro_symbolic",
            "epistemology",
            "strategify"
        ],
        "context": "Cross-Language Neuro-Symbolic Logic Bridges (SWI-Prolog & Clojure MCTS)",
        "distilled_learning": "# KI: Cross-Language Neuro-Symbolic Logic Bridges (SWI-Prolog & Clojure MCTS)\n\n## Operational Summary\nPairing agent simulations with formal declarative reasoning requires robust cross-language bridges. `StrategicBridge` interfaces SWI-Prolog knowledge bases (`traits.pl`) to assert world states and verify knowledge claims (`knows/believes`), while `ClojureBridge` executes subprocess Leiningen MCTS pipelines to branch counterfactual timelines and evaluate strategic utilities across alternate decision histories."
    }
]

for ki in kis:
    ki_dir = knowledge_root / ki["id"]
    ki_dir.mkdir(parents=True, exist_ok=True)
    
    meta_path = ki_dir / "metadata.json"
    with open(meta_path, "w", encoding="utf-8") as f:
        json.dump(ki, f, indent=2)
        
    summary_path = ki_dir / "summary.md"
    summary_content = f"""# {ki['title']}

## Metadata
- **KI ID**: `{ki['id']}`
- **Source Target**: `{ki['source_target']}`
- **Format**: `{ki['detected_format']}`
- **Timestamp**: `{ki['timestamp']}`
- **Status**: `{ki['isnad']['status']}`

## Distilled Learning
{ki['distilled_learning']}

## Primary Lineage
"""
    for claim in ki['isnad']['claims']:
        summary_content += f"- **Assertion**: {claim['assertion']}\n"
        for line in claim['lineage']:
            summary_content += f"  - `{line['node_type']}`: `{line['uri']}` (Verified: {line['verified']})\n"
            
    summary_path.write_text(summary_content, encoding="utf-8")
    print(f"Committed KI: {ki['id']}")

# 2. Author Distilled Skill: game-theoretic-swarm-deliberator
skill_dir = skills_root / "game-theoretic-swarm-deliberator"
skill_dir.mkdir(parents=True, exist_ok=True)

skill_md = """---
name: game-theoretic-swarm-deliberator
description: Orchestrate multi-persona LLM agent swarms to deliberate multi-domain strategic actions and resolve game-theoretic payoff matrices using Borda count, weighted majority, and unanimous consensus voting rules. Trigger when coordinating domain ministers (Defense, Epidemiology, Finance, Diplomacy), resolving payoff matrices, running multi-agent wargames, or aggregating strategic proposals.
---

# Game-Theoretic Swarm Deliberator: Multi-Persona Action & Payoff Voting Engine

`game-theoretic-swarm-deliberator` is the multi-agent consensus and game-theoretic voting engine distilled from the Strategify simulation harness. It orchestrates parallel domain personas (e.g. Defense, Epidemiology, Finance, Diplomacy, Legal) to deliberate strategic options and evaluate candidate payoff matrices using formal social choice voting rules.

Every deliberation session follows a deterministic 5-stage progression:

```
[1. Snapshot & Persona Fan-Out] → [2. Parallel Deliberation] → [3. Payoff Matrix Formulation] → [4. Voting & Consensus Synthesis] → [5. Verification & Action Dispatch]
```

See [CARD.md](CARD.md) for the companion summary card, voting rule cheat sheet, and invariant checklist.

---

## The 5-Stage Deliberation Progression

### Stage 1: Snapshot & Persona Fan-Out
Ingest the multi-domain simulation state snapshot and configure persona priority weights:
1. **Domain Minister Personas**:
   - `Defense` (Priority Weight: 1.2x) — Focuses on readiness, spectrum allocation, EW jamming, and deterrent force posture.
   - `Epidemiology` (Priority Weight: 1.1x) — Focuses on transmission rates ($R_0$), NPI lockdowns, and vaccine R&D.
   - `Finance` (Priority Weight: 1.0x) — Focuses on GDP growth, trade tariffs, supply chain chokepoint resilience, and inflation.
   - `Diplomacy` (Priority Weight: 1.0x) — Focuses on bilateral tensions, treaty compliance, multilateral summits, and alliance pacts.
2. **Provider Routing**: Query live providers (Ollama, OpenAI, Anthropic) or engage deterministic rule-based heuristic fallbacks.

> **Completion criterion**: Persona roster initialized with domain priority weights and state snapshot summary.

---

### Stage 2: Parallel Deliberation & Proposal Generation
Each persona independently reviews the domain snapshot and emits a structured proposal:
- `persona_name`: Name and role identifier.
- `domain`: Functional portfolio.
- `recommended_action`: Proposed tactical or policy action.
- `confidence_score`: Float between $0.0$ and $1.0$.
- `reasoning_chain`: Step-by-step rationale citing snapshot metrics.

> **Completion criterion**: Structured `AgentProposal` objects harvested from 100% of participating personas.

---

### Stage 3: Payoff Matrix & Action Candidate Formulation
Formulate the normal-form game or strategic candidate vector:
- Construct candidate action profiles $A = (a_1, a_2, \dots, a_k)$ or payoff candidate matrices.
- Align candidate choices against current adversary threat models and environmental stress factors.

> **Completion criterion**: Candidate action profile set or payoff candidate matrix array populated.

---

### Stage 4: Voting & Consensus Synthesis
Evaluate candidate options using the designated social choice aggregation rule:
1. **Borda Count Voting (`voting_rule="borda"`)**:
   - Each persona ranks candidates from best to worst.
   - Scores are assigned: $(N - \text{rank}) \times \text{priority\_weight}$.
   - The candidate with the maximum cumulative Borda score is selected as the winning action.
2. **Weighted Majority Voting (`voting_rule="majority"`)**:
   - Each persona casts its top preference weighted by its priority multiplier.
   - The candidate receiving the plurality of weighted votes wins.
3. **Unanimous Consensus (`voting_rule="unanimous"`)**:
   - Requires top-choice unanimity across all personas; defaults to safest defensive candidate upon deadlock.

> **Completion criterion**: Winning strategic payload synthesized and composite consensus score calculated ($\in [0, 1]$).

---

### Stage 5: Verification & Action Dispatch
1. Validate consensus action vector against structural safety invariants and treaty compliance checks.
2. Dispatch action vector to simulation stepping engine or external execution environment.
3. Record deliberation transcript and consensus score to execution session history.

> **Completion criterion**: Deliberation result validated and dispatched with zero unhandled exceptions.

---

## Voting Rule Matrix Reference

| Voting Rule | Mathematical Formulation | Best Used For | Deadlock Behavior |
|---|---|---|---|
| **Borda Count** | $\text{Score}(c) = \sum_{p} (N - \text{rank}_p(c)) \cdot w_p$ | Multi-criteria trade-offs with conflicting priorities | Max score tie-breaker |
| **Weighted Majority** | $\text{Votes}(c) = \sum_{p: \text{top}(p)=c} w_p$ | High-tempo tactical decision-making | Highest weight persona |
| **Unanimous** | $\forall p_i, p_j: \text{top}(p_i) = \text{top}(p_j)$ | High-stakes nuclear/escalation thresholds | Conservative fallback |

---

## Anti-Patterns

- **Monolithic Persona Blending** — Collapsing distinct domain perspectives into a single generic prompt, eroding domain tension and realistic trade-off modeling.
- **Unweighted Aggregation** — Treating critical life-safety domains (Epidemiology, Defense) identically to soft diplomacy during existential crises.
- **Silent API Failure** — Crashing the swarm when an external LLM endpoint times out instead of engaging deterministic rule-based heuristic fallbacks.
- **Unranked Payoff Guessing** — Choosing payoff candidates without structured social choice aggregation.
"""

card_md = """# Skill Summary Card: `game-theoretic-swarm-deliberator`

```
┌────────────────────────────────────────────────────────┐
│               SKILL SUMMARY CARD                       │
├────────────────────────────────────────────────────────┤
│ Name:        game-theoretic-swarm-deliberator          │
│ Category:    multi_agent / game_theory / simulation    │
│ Invocation:  /game-theoretic-swarm-deliberator         │
│ Trigger:     "deliberate swarm", "swarm voting",       │
│              "resolve payoff matrix", "wargame swarm"  │
│ Version:     1.0.0                                     │
│ Requires:    "compute-model-assessor"                  │
│ Provides:    "multi_persona_consensus_deliberation"    │
├────────────────────────────────────────────────────────┤
│ Target:      Synthesize domain minister proposals into │
│              game-theoretic consensus action vectors.  │
└────────────────────────────────────────────────────────┘
```

---

## The 5-Stage Deliberation Progression

| Stage | Objective | Primary Artifact / Output | Completion Gate |
|---|---|---|---|
| **1. Snapshot & Fan-Out** | Ingest state & configure persona weights | Persona roster | Weights initialized |
| **2. Parallel Deliberation** | Harvest structured domain proposals | `AgentProposal` array | 100% persona coverage |
| **3. Payoff Formulation** | Build candidate payoff profile matrix | Candidate action set | Candidate set non-empty |
| **4. Voting Synthesis** | Apply Borda count / Majority / Unanimity | `SwarmDeliberationResult` | Winning action selected |
| **5. Action Dispatch** | Verify safety & dispatch action vector | Step execution payload | Zero unhandled errors |

---

## Invariants & Guardrails

- [ ] **Heuristic Fallback Invariant**: Maintain deterministic rule engine fallback for all personas if live LLM endpoints fail.
- [ ] **Weighted Priority Invariant**: Weight persona votes according to domain urgency (e.g. Defense 1.2x, Epidemiology 1.1x).
- [ ] **Structured Proposal Invariant**: Require explicit confidence scores and reasoning chains on every proposal.
- [ ] **Formal Voting Invariant**: Execute mathematical voting algorithms (Borda count / Majority) rather than subjective choice.
"""

(skill_dir / "SKILL.md").write_text(skill_md, encoding="utf-8")
(skill_dir / "CARD.md").write_text(card_md, encoding="utf-8")
print(f"Scaffolded Skill: game-theoretic-swarm-deliberator")
