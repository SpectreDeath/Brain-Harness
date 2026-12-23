---
schema: "harness_card/1"
name: "harness-ontology-spider"
domain: "ontology_reasoning"
icm_form: "system_map"
version: "1.0.0"
cli: ".agents/skills/ontology-spider/scripts/ont_cli.py"
capabilities: ["formal_dialog_closure", "shacl_policy_filtering", "laya_entropy_ranking", "provo_explainability", "bitemporal_as_of_query", "cycle_safe_subclass_check", "semantic_answerability_gate", "certified_metric_governance"]
requires_ports: ["kg_triples/1", "json/any"]
provides_ports: ["pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1", "action_proposal/1"]
snap_targets: ["harness-knowledge-graph", "harness-portal-hub"]
delegates_to: ["harness-knowledge-graph", "harness-memory-graph"]
invariants: ["Rule 55 Strict Reachability", "Acyclicity Guard"]
---

```ascii
┌──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-ontology-spider                                                                                                                                                                                           │
│ Category: ontology_reasoning                                                                                                                                                                                             │
│ Version: 1.0.0                                                                                                                                                                                                           │
│ Invocation: python .agents/skills/ontology-spider/scripts/ont_cli.py                                                                                                                                                     │
│ Triggers: "ontology", "dialog", "shacl", "provo", "entropy", "laya", "reasoning", "bitemporal"                                                                                                                           │
│ Requires: "kg_triples/1", "json/any"                                                                                                                                                                                     │
│ Provides: "pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1", "action_proposal/1"                                                                                                                             │
│ Target: Query, traverse, and audit Knowledge Vaults and domain ontologies using SWI-Prolog/Python .dialog logic, Laya attribute-entropy ranking, SHACL-AF policies, PROV-O explainability, and bi-temporal as_of checks. │
└──────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Formal Ontology Reasoning, SHACL-AF Governance & Vault Audit Harness (`harness-ontology-spider`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Query, traverse, and audit Knowledge Vaults and domain ontologies using SWI-Prolog/Python .dialog logic, Laya attribute-entropy ranking, SHACL-AF policies, PROV-O explainability, and bi-temporal as_of checks.
- **Epistemic Stance:** Closed-world formal logic (Rule 55): never invent synthetic edges; return explicit no_path when disconnected and verify acyclicity on subClassOf hierarchies.
- **ICM Form:** `system_map` | **Core Package:** `ont_core`

### Use Cases

- **Use Case 1:** Execute formal .dialog transitive, shortest-path, closed-world negation, and cardinality queries alongside Laya entropy attribute ranking over .harness/knowledge/.
- **Use Case 2:** Enforce SHACL-AF triple filtering, cycle-safe subClassOf validation, dual named-graph PROV-O traces, and bi-temporal edge normalization.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Parse Facts & Triples** | Ingest kg_triples/1 or .dialog facts boundedly | `fact_store` | All facts carry subject/predicate/object and provenance |
| **Stage 2: Check Acyclicity & SHACL** | Verify subClassOf DAGs are cycle-free and apply SHACL-AF rules | `validated_graph` | SHACL policy violations flagged; zero unguarded cycles |
| **Stage 3: Execute Logical Closure** | Run .dialog shortest-path, transitive, cardinality & as_of queries | `reasoned_answer` | PROV-O trace explains every inferred or negated fact |
| **Stage 4: Emit Reasoned Envelope** | Emit envelope/1 and verified kg_triples/1 | `kg_triples/1` | Envelope checksum and PROV-O trace verified |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/ontology-spider/scripts/ont_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/ont_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `query-dialog` | `python .agents/skills/ontology-spider/scripts/ont_cli.py query-dialog` | Run cycle-safe .dialog transitive, shortest-path, negation & cardinality queries. |
| `bridge-aliases` | `python .agents/skills/ontology-spider/scripts/ont_cli.py bridge-aliases` | Infer same_as triples linking shared entity labels across multiple .dialog or kg_triples/1 files. |
| `rank-entropy` | `python .agents/skills/ontology-spider/scripts/ont_cli.py rank-entropy` | Rank attributes by Shannon/Laya information gain. |
| `score-decision` | `python .agents/skills/ontology-spider/scripts/ont_cli.py score-decision` | Compute Laya temperature-clamped softmax and normalized entropy confidence. |
| `filter-shacl` | `python .agents/skills/ontology-spider/scripts/ont_cli.py filter-shacl` | Apply SHACL-AF subject-IRI/predicate policy filtering to triples. |
| `prov-trace` | `python .agents/skills/ontology-spider/scripts/ont_cli.py prov-trace` | Build dual named-graph PROV-O trace separating observed vs. inferred claims. |
| `normalize-temporal` | `python .agents/skills/ontology-spider/scripts/ont_cli.py normalize-temporal` | Normalize bi-temporal edges, clamp future-dated timestamps & evaluate as_of. |
| `inspect-bundle` | `python .agents/skills/ontology-spider/scripts/ont_cli.py inspect-bundle` | Inspect and verify an ont_core.bundle/2 file. |
| `kg-export` | `python .agents/skills/ontology-spider/scripts/ont_cli.py kg-export` | Export ont_core.kg_triples/1 triples for harness-knowledge-graph. |
| `audit-ontology` | `python .agents/skills/ontology-spider/scripts/ont_cli.py audit-ontology` | Audit Minimum Viable Ontology owners, conflicting metric definitions & schema drift. |
| `check-answerable` | `python .agents/skills/ontology-spider/scripts/ont_cli.py check-answerable` | Refuse queries whose business terms or columns lack certified ontology backing. |
| `verify-answer` | `python .agents/skills/ontology-spider/scripts/ont_cli.py verify-answer` | Verify post-execution answer grounding, join fanout risk & truncation honesty. |
| `run-pipeline` | `python .agents/skills/ontology-spider/scripts/ont_cli.py run-pipeline` | Run the end-to-end ontology-spider reasoning pipeline on a manifest. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Persist reasoned/validated closure triples back to fused KG |
| `->FEEDS` (`action_proposal/1`) | `harness-portal-hub` | check-answerable -> eval-action: Gate ontology-verified typed action proposals through Portal-Hub approval policy |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-agent-reliability` | Audit harness-agent-reliability triples with SHACL-AF / PROV-O ontology policies |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-arch-modernizer` | Audit harness-arch-modernizer triples with SHACL-AF / PROV-O ontology policies |
| `<-PRECEDES` (`kg_triples/1`) | `harness-cloud-k8s` | Run formal .dialog policy queries over K8s posture triples |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-context-economizer` | Audit harness-context-economizer triples with SHACL-AF / PROV-O ontology policies |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-data-lakehouse` | Audit harness-data-lakehouse triples with SHACL-AF / PROV-O ontology policies |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-data-viz` | Reason over `harness-data-viz` metric correlations and entity triples via `.dialog` and SHACL |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-docs-architect` | Audit harness-docs-architect triples with SHACL-AF / PROV-O ontology policies |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-electronics-lab` | Run formal SHACL-AF / PROV-O policy audit over BOM & safety triples |
| `<-PRECEDES` (`kg_triples/1`) | `harness-geospatial-gis` | Run formal topological/temporal spatial checks |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-interface-studio` | Audit `harness-interface-studio` provenance triples with formal ontology rules |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-kernel-plugin-dev` | Audit harness-kernel-plugin-dev triples with SHACL-AF / PROV-O ontology policies |
| `<-FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | Execute formal .dialog, SHACL-AF & Laya entropy reasoning over fused triples |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-literature-media-forge` | Audit harness-literature-media-forge triples with SHACL-AF / PROV-O ontology policies |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-memory-graph` | Audit harness-memory-graph triples with SHACL-AF / PROV-O ontology policies |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-mind-artifact-miner` | Audit harness-mind-artifact-miner triples with SHACL-AF / PROV-O ontology policies |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-ml-ops` | Audit `harness-ml-ops` provenance triples with formal ontology rules |
| `<-FEEDS` (`kg_triples/1`) | `harness-osint` | Audit Isnad lineage and SHACL rules over OSINT triples |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-portal-hub` | Audit `harness-portal-hub` provenance triples with formal ontology rules |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-repo-distiller` | Audit harness-repo-distiller triples with SHACL-AF / PROV-O ontology policies |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-repo-plugin-forge` | Audit harness-repo-plugin-forge triples with SHACL-AF / PROV-O ontology policies |
| `<-PRECEDES` (`kg_triples/1`) | `harness-reverse-engineering` | Query exported binary artifact and capability triples via ontology spider |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-runtime-governor` | Audit harness-runtime-governor triples with SHACL-AF / PROV-O ontology policies |
| `<-PRECEDES` (`kg_triples/1`) | `harness-security-forensics` | Evaluate security policy closures and PROV-O provenance |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-self-evolution` | Audit harness-self-evolution triples with SHACL-AF / PROV-O ontology policies |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-skill-factory` | Audit harness-skill-factory triples with SHACL-AF / PROV-O ontology policies |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-stylometry-forensics` | kg-export -> query-dialog: Audit stylometric provenance & epistemic hypotheses with SHACL-AF / PROV-O |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-swarm-orchestrator` | Audit harness-swarm-orchestrator triples with SHACL-AF / PROV-O ontology policies |
| `<-COMPLEMENTS` (`kg_triples/1`) | `harness-ui-ux` | Validate `harness-ui-ux` provenance triples with formal ontology rules |

## Anti-Patterns

- **Do NOT use for `neo4j_cypher_etl`** — Neo4j Cypher UNWIND batch ETL and recursive SQL CTE pipelines belong to harness-knowledge-graph. (Delegate to `harness-knowledge-graph`)
- **Do NOT use for `fuzzy_embedding_search`** — Fuzzy lexical/MinHash retrieval belongs to harness-memory-graph where formal logical closure is not needed. (Delegate to `harness-memory-graph`)

## Mandatory Invariants Checklist

- [ ] **Rule 55 Strict Reachability**: Return empty chain/no_path when disconnected; never invent edges.
- [ ] **Acyclicity Guard**: SubClassOf and transitive traversals must check cycles before closure.
