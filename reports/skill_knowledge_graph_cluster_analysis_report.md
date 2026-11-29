# Skill Knowledge Graph: Modular Cluster Analysis & Topology Report

> [!IMPORTANT]
> **Executive Graph Summary**: The Brain Harness Skill Knowledge Graph comprises **149 active skill nodes**, **81 categories**, and **1058 directed relationship edges**. Using modular community detection and normalized bipartite affinity calculations, the graph partitions into **19 cohesive functional clusters**, linked by **55 cross-cluster macro-bridges** and yielding **22 emergent macro-capabilities**.

An interactive dark-mode HTML visual brief with Mermaid diagrams is available at:
- Workspace Report: [`skill_knowledge_graph_cluster_analysis.html`](skill_knowledge_graph_cluster_analysis.html)

---

## 1. Graph Macro-Topology & Edge Typology

### 1.1 Structural Graph Metrics
- **Total Registered Nodes**: $149$ skills (+ $81$ category boundary vertices)
- **Total Directed Edges**: $1058$
- **Average Node Degree**: $7.10$ edges / node

### 1.2 Directed Edge Breakdown
The graph models five distinct edge semantics:

| Edge Type | Total Count | Average Weight | Operational Semantics |
|---|---|---|---|
| **`EdgeType.MITIGATES`** | **612** | $1.00$ | Anti-pattern or failure-mode guard; skill $A$ actively prevents defect $B$. |
| **`EdgeType.REQUIRES`** | **283** | $1.00$ | Hard operational prerequisite; skill $A$ cannot execute without skill $B$. |
| **`EdgeType.BELONGS_TO`** | **149** | $1.00$ | Category taxonomic membership; maps skill to primary ecosystem domain. |
| **`EdgeType.PRECEDES`** | **11** | $1.00$ | Strict sequential pipeline order in multi-stage DAGs. |
| **`EdgeType.FEEDS`** | **3** | $1.00$ | Asynchronous artifact streaming conduit between analytical processes. |

```mermaid
pie title Edge Types Distribution (Total: 1058)
    "MITIGATES (Anti-Patterns)" : 612
    "REQUIRES (Prerequisites)" : 283
    "BELONGS_TO (Taxonomy)" : 149
    "PRECEDES (Ordering)" : 11
    "FEEDS (Data Streaming)" : 3
```

---

## 2. Centrality & Hub Node Analysis

### 2.1 Top 10 Out-Degree Hubs (Orchestrators & Dispersers)

| Rank | Skill Node | Out-Degree |
|---|---|---|
| 1 | **`ask-matt`** | **23** |
| 2 | **`media-to-vault-pipeline`** | **6** |
| 3 | **`temp-artifact-miner`** | **6** |
| 4 | **`deep-skill-forge`** | **5** |
| 5 | **`legacy-modernization-pipeline`** | **5** |
| 6 | **`mantis-security-review`** | **5** |
| 7 | **`mind-reader`** | **5** |
| 8 | **`multimedia-intelligence-forge`** | **5** |
| 9 | **`open-source-gis-architect`** | **5** |
| 10 | **`swarm-reflection-optimizer`** | **5** |

### 2.2 Top 10 In-Degree Authorities (Foundational Ecosystem Keystones)

| Rank | Authority Node | In-Degree |
|---|---|---|
| 1 | **`crafting-skills`** | **34** |
| 2 | **`epistemic-isnad-audit`** | **19** |
| 3 | **`agent-harness-architect`** | **14** |
| 4 | **`epistemic-memory-lifecycle`** | **10** |
| 5 | **`data-topology-mapper`** | **10** |
| 6 | **`deepen-architecture`** | **9** |
| 7 | **`agent-skill-sdlc`** | **8** |
| 8 | **`book-to-skill-forge`** | **7** |
| 9 | **`adversarial-agent-verifier`** | **7** |
| 10 | **`codebase-design`** | **7** |

---

## 3. The 19 Functional Clusters

The graph naturally partitions into **19 functional clusters** using bipartite affinity community detection:

```mermaid
graph LR
    subgraph MacroEcosystem["Brain Harness Macro-Clusters"]
      C1["Cluster 1: Plugin Seam And Mirror Auditor (23)"]
      C2["Cluster 2: Ask Matt (23)"]
      C3["Cluster 3: Agent Harness Architect (22)"]
      C4["Cluster 4: External Repo Bridge Forge (13)"]
      C5["Cluster 5: Deep Skill Forge (11)"]
      C6["Cluster 6: Mind Reader (10)"]
      C7["Cluster 7: Codebase Context Governor (8)"]
      C8["Cluster 8: Ebbinghaus Memory Governor (8)"]
      C9["Cluster 9: Mantis Security Review (5)"]
      C10["Cluster 10: Bigquery Augmented Analytics (4)"]
      C11["Cluster 11: Architecture Deepening Workflow (3)"]
      C12["Cluster 12: Brain Artifact Miner (3)"]
      C13["Cluster 13: Knowledge Graph Pipeline (3)"]
      C14["Cluster 14: Writing Beats (3)"]
      C15["Cluster 15: Data Topology Mapper (2)"]
      C16["Cluster 16: Cloud Infrastructure Architect (2)"]
      C17["Cluster 17: Codebase Design (2)"]
      C18["Cluster 18: Deepselect Topk Optimizer (2)"]
      C19["Cluster 19: Headroom Context Optimizer (2)"]
    end
```

### Detailed Cluster Profiles

| Cluster ID & Name | Size | Internal Edges | Cohesion Score | Pipeline Connectedness | Central Hub | Member Skills |
|---|---|---|---|---|---|---|
| **`cluster_01_plugin_seam_and_mirror_auditor`**<br>*Plugin Seam And Mirror Auditor & Domain Peers* | **23** | 8 | 0.10 | 0.75 | `plugin-seam-and-mirror-auditor` | `adversarial-agent-verifier`, `agent-instruction-architect`, `agentwikis-router`, `chatbotx`, `claude-handoff`, `deterministic-validation-loop`, `gemini-vercel-streaming-chatbot`, `geospatial-disaster-simulation`, `git-guardrails-claude-code`, `gods-eye-view`, `gradio-app-architect`, `harness-reflector`, `hyperframes-video-architect`, `icm-workspace-architect`, `migrate-to-shoehorn`, `plugin-seam-and-mirror-auditor`, `python-dataclass-architect`, `r-language-server-toolkit`, `repo-doc-synchronizer`, `scaffold-exercises`, `setup-pre-commit`, `tdd`, `writing-for-agents` |
| **`cluster_02_ask_matt`**<br>*Ask Matt & Domain Peers* | **23** | 40 | 0.10 | 1.00 | `ask-matt` | `ask-matt`, `code-review`, `diagnosing-bugs`, `domain-modeling`, `grill-me`, `grill-with-docs`, `grilling`, `handoff`, `implement`, `improve-codebase-architecture`, `loop-me`, `prototype`, `research`, `resolving-merge-conflicts`, `setup-matt-pocock-skills`, `teach`, `to-questionnaire`, `to-spec`, `to-tickets`, `triage`, `wait-what`, `wayfinder`, `wizard` |
| **`cluster_03_agent_harness_architect`**<br>*Agent Harness Architect & Domain Peers* | **22** | 21 | 0.10 | 0.33 | `agent-harness-architect` | `agent-harness-architect`, `agentic-reliability-harness`, `agora-mcp-workbench-architect`, `ai-agent-engineer`, `ai-native-harness-engineer`, `coding-harness-calibrator`, `compute-model-assessor`, `context-engineering-architect`, `dynamic-model-router`, `elephant-goldfish-governor`, `game-theoretic-swarm-deliberator`, `harness-compass`, `multi-bot-desk-orchestrator`, `orca-orchestrator`, `pi-coding-harness`, `proactive-ticket-orchestrator`, `prompt-pruning-architect`, `self-evaluating-ai-pipeline`, `shim-harness-governor`, `skill-eval-assurance-runner`, `ts-agent-harness-constructor`, `uncertainty-aware-ai-architect` |
| **`cluster_04_external_repo_bridge_forge`**<br>*External Repo Bridge Forge & Domain Peers* | **13** | 6 | 0.10 | 0.33 | `external-repo-bridge-forge` | `agent-desktop-operator`, `agent-reach-browser-bridge`, `ai-file-analysis-agent`, `book-to-skill-forge`, `cellcog-multimodal`, `developer-docs-architect`, `external-repo-bridge-forge`, `media-to-vault-pipeline`, `multimedia-intelligence-forge`, `open-source-gis-architect`, `reconstruction-obligation-ledger`, `recursive-harness-refiner`, `youtube-transcript-fetcher` |
| **`cluster_05_deep_skill_forge`**<br>*Deep Skill Forge & Domain Peers* | **11** | 12 | 0.11 | 0.33 | `deep-skill-forge` | `agent-skill-sdlc`, `codebase-context-architect`, `crafting-skills`, `deep-skill-forge`, `deepen-architecture`, `discovery-index-scout`, `hf-datasets-engineer`, `python-diagrams-architect`, `repo-to-plugin-forge`, `repo-triad-forge`, `system-design-architect` |
| **`cluster_06_mind_reader`**<br>*Mind Reader & Domain Peers* | **10** | 11 | 0.12 | 0.33 | `mind-reader` | `deep-repo-auditor`, `epistemic-isnad-audit`, `epistemic-memory-lifecycle`, `mind-reader`, `pre-commit-security-guard`, `repo-reader`, `sme-ann-backprop`, `structured-data-scout`, `survival-analysis`, `swarm-reflection-optimizer` |
| **`cluster_07_codebase_context_governor`**<br>*Codebase Context Governor & Domain Peers* | **8** | 3 | 0.10 | 0.67 | `codebase-context-governor` | `agent-skills-architect`, `codebase-context-governor`, `context-anti-rot-sync`, `legacy-modernization-pipeline`, `legacy-refactoring-guardian`, `pr-lens-visualizer`, `responsible-ai-prototyping`, `ui-behavior-primitive-architect` |
| **`cluster_08_ebbinghaus_memory_governor`**<br>*Ebbinghaus Memory Governor & Domain Peers* | **8** | 5 | 0.10 | 0.75 | `ebbinghaus-memory-governor` | `context-type-system`, `ebbinghaus-memory-governor`, `graphiti-zep-memory-governor`, `media-mind-forge`, `okf-memory-governor`, `ontological-engineering-coach`, `ontology-spider`, `trustgraph-ontology-governor` |
| **`cluster_09_mantis_security_review`**<br>*Mantis Security Review & Domain Peers* | **5** | 4 | 0.20 | 0.75 | `mantis-security-review` | `ai-red-teaming-architect`, `differential-facet-verifier`, `ethical-hacker-networking`, `mantis-security-review`, `rea-reverse-engineering` |
| **`cluster_10_bigquery_augmented_analytics`**<br>*Bigquery Augmented Analytics & Domain Peers* | **4** | 3 | 0.25 | 0.67 | `bigquery-augmented-analytics` | `bigquery-augmented-analytics`, `data-management-architect`, `garf-reporting-architect`, `paperless-document-pipeline` |
| **`cluster_11_architecture_deepening_workflow`**<br>*Architecture Deepening Workflow & Domain Peers* | **3** | 1 | 0.17 | 0.50 | `architecture-deepening-workflow` | `architecture-deepening-workflow`, `hf-doc-builder-architect`, `monolith-decomposition-engine` |
| **`cluster_12_brain_artifact_miner`**<br>*Brain Artifact Miner & Domain Peers* | **3** | 3 | 0.50 | 1.00 | `brain-artifact-miner` | `brain-artifact-miner`, `conversation-trajectory-miner`, `temp-artifact-miner` |
| **`cluster_13_knowledge_graph_pipeline`**<br>*Knowledge Graph Pipeline & Domain Peers* | **3** | 3 | 0.50 | 1.00 | `knowledge-graph-pipeline` | `knowledge-graph-pipeline`, `neo4j-knowledge-graph-architect`, `sql-recursive-graph-traversal` |
| **`cluster_14_writing_beats`**<br>*Writing Beats & Domain Peers* | **3** | 0 | 0.10 | 0.00 | `writing-beats` | `writing-beats`, `writing-fragments`, `writing-shape` |
| **`cluster_15_data_topology_mapper`**<br>*Data Topology Mapper & Domain Peers* | **2** | 0 | 0.10 | 0.00 | `data-topology-mapper` | `data-topology-mapper`, `questio-reflection` |
| **`cluster_16_cloud_infrastructure_architect`**<br>*Cloud Infrastructure Architect & Domain Peers* | **2** | 0 | 0.10 | 0.00 | `cloud-infrastructure-architect` | `cloud-infrastructure-architect`, `kubernetes-drift-guardian` |
| **`cluster_17_codebase_design`**<br>*Codebase Design & Domain Peers* | **2** | 1 | 0.50 | 1.00 | `codebase-design` | `codebase-design`, `setup-ts-deep-modules` |
| **`cluster_18_deepselect_topk_optimizer`**<br>*Deepselect Topk Optimizer & Domain Peers* | **2** | 1 | 0.50 | 1.00 | `deepselect-topk-optimizer` | `deepselect-topk-optimizer`, `neural-network-from-scratch` |
| **`cluster_19_headroom_context_optimizer`**<br>*Headroom Context Optimizer & Domain Peers* | **2** | 1 | 0.50 | 1.00 | `headroom-context-optimizer` | `headroom-context-optimizer`, `token-economizer` |

---

## 4. Cross-Cluster Macro-Bridges

The graph contains **55 cross-cluster macro-bridges** linking distinct functional clusters.

---

## 5. Synthesized Emergent Macro-Capabilities (22)

The skill clustering engine reports **22 emergent macro-capabilities** (canonical templates and synthesized cluster pipelines):

| # | Capability ID | Invocation Mode | Pipeline Connectedness | Recommended Pipeline |
|---|---|---|---|---|
| 1 | **`cap_synth_cluster_01_plugin_seam_and_mirror_auditor`** | `autonomous` | 0.75 | `python-dataclass-architect` -> `geospatial-disaster-simulation` -> `gods-eye-view` -> `chatbotx` -> `plugin-seam-and-mirror-auditor` |
| 2 | **`cap_synth_cluster_02_ask_matt`** | `autonomous` | 1.00 | `code-review` -> `diagnosing-bugs` -> `domain-modeling` -> `grilling` -> `prototype` |
| 3 | **`cap_agentic_swarm_self_evolution`** | `autonomous` | 0.33 | `orca-orchestrator` -> `game-theoretic-swarm-deliberator` -> `sme-ann-backprop` -> `swarm-reflection-optimizer` |
| 4 | **`cap_harness_calibration_evolution`** | `autonomous` | 0.33 | `agent-harness-architect` -> `coding-harness-calibrator` -> `ai-native-harness-engineer` -> `harness-compass` |
| 5 | **`cap_multimedia_vault_distillation`** | `autonomous` | 0.33 | `youtube-transcript-fetcher` -> `media-mind-forge` -> `epistemic-isnad-audit` -> `media-to-vault-pipeline` |
| 6 | **`cap_foreign_repo_ingestion_deepening`** | `autonomous` | 0.33 | `repo-reader` -> `repo-to-plugin-forge` -> `deepen-architecture` -> `adversarial-agent-verifier` |
| 7 | **`cap_legacy_modernization_safety_net`** | `autonomous` | 0.67 | `data-topology-mapper` -> `legacy-refactoring-guardian` -> `legacy-modernization-pipeline` -> `adversarial-agent-verifier` |
| 8 | **`cap_context_anti_rot_governance`** | `autonomous` | 1.00 | `codebase-context-governor` -> `context-anti-rot-sync` -> `agent-instruction-architect` -> `codebase-context-architect` |
| 9 | **`cap_synth_cluster_08_ebbinghaus_memory_governor`** | `autonomous` | 0.75 | `okf-memory-governor` -> `ebbinghaus-memory-governor` -> `context-type-system` -> `graphiti-zep-memory-governor` -> `ontology-spider` |
| 10 | **`cap_synth_cluster_09_mantis_security_review`** | `autonomous` | 0.75 | `differential-facet-verifier` -> `rea-reverse-engineering` -> `mantis-security-review` -> `ethical-hacker-networking` -> `ai-red-teaming-architect` |
| 11 | **`cap_enterprise_lakehouse_governance`** | `autonomous` | 0.67 | `structured-data-scout` -> `data-management-architect` -> `bigquery-augmented-analytics` -> `garf-reporting-architect` |
| 12 | **`cap_synth_cluster_11_architecture_deepening_workflow`** | `autonomous` | 0.50 | `monolith-decomposition-engine` -> `architecture-deepening-workflow` -> `hf-doc-builder-architect` |
| 13 | **`cap_synth_cluster_12_brain_artifact_miner`** | `autonomous` | 1.00 | `conversation-trajectory-miner` -> `brain-artifact-miner` -> `temp-artifact-miner` |
| 14 | **`cap_ontological_graph_engineering`** | `autonomous` | 1.00 | `ontological-engineering-coach` -> `knowledge-graph-pipeline` -> `sql-recursive-graph-traversal` |
| 15 | **`cap_synth_cluster_14_writing_beats`** | `human_only` | 0.00 | `writing-beats` -> `writing-fragments` -> `writing-shape` |
| 16 | **`cap_synth_cluster_15_data_topology_mapper`** | `autonomous` | 0.00 | `data-topology-mapper` -> `questio-reflection` |
| 17 | **`cap_synth_cluster_16_cloud_infrastructure_architect`** | `autonomous` | 0.00 | `cloud-infrastructure-architect` -> `kubernetes-drift-guardian` |
| 18 | **`cap_synth_cluster_17_codebase_design`** | `human_only` | 1.00 | `codebase-design` -> `setup-ts-deep-modules` |
| 19 | **`cap_sparse_neural_calculus`** | `autonomous` | 1.00 | `neural-network-from-scratch` -> `deepselect-topk-optimizer` |
| 20 | **`cap_synth_cluster_19_headroom_context_optimizer`** | `autonomous` | 1.00 | `headroom-context-optimizer` -> `token-economizer` |
| 21 | **`cap_adversarial_security_gate`** | `autonomous` | 0.00 | `questio-reflection` -> `pre-commit-security-guard` -> `adversarial-agent-verifier` |
| 22 | **`cap_docs_as_code_ast_pipeline`** | `autonomous` | 1.00 | `repo-doc-synchronizer` -> `developer-docs-architect` -> `hf-doc-builder-architect` |
