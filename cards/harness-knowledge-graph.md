---
schema: "harness_card/1"
name: "harness-knowledge-graph"
domain: "data_engineering"
icm_form: "knowledge_bundle"
version: "1.0.0"
cli: ".agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py"
capabilities: ["kg_triple_fusion", "gruber_ontology_validation", "cypher_linting", "sql_cte_verification", "property_graph_ingestion"]
requires_ports: ["kg_triples/1", "json/any"]
provides_ports: ["pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-ontology-spider"]
delegates_to: ["harness-cloud-k8s", "harness-ontology-spider"]
invariants: ["Provenance Preservation", "Bounded Recursion"]
---

```ascii
┌────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-knowledge-graph                                                                                                                         │
│ Category: data_engineering                                                                                                                             │
│ Version: 1.0.0                                                                                                                                         │
│ Invocation: python .agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py                                                                           │
│ Triggers: "knowledge-graph", "triples", "cypher", "ontology", "gruber", "fusion", "bitemporal"                                                         │
│ Requires: "kg_triples/1", "json/any"                                                                                                                   │
│ Provides: "pipeline_report/1", "envelope/1", "bundle/2", "kg_triples/1"                                                                                │
│ Target: Model domain ontologies under Gruber criteria and ingest governed tabular corpora into Neo4j property graphs or recursive SQL CTE hierarchies. │
└────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Knowledge Graph & Ontology Pipeline Harness (`harness-knowledge-graph`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Model domain ontologies under Gruber criteria and ingest governed tabular corpora into Neo4j property graphs or recursive SQL CTE hierarchies.
- **Epistemic Stance:** Gruber ontology discipline + provenance-preserving fusion: every fused triple retains its upstream ev:<sha256> provenance and inferred status.
- **ICM Form:** `knowledge_bundle` | **Core Package:** `kg_core`

### Use Cases

- **Use Case 1:** Validate domain ontology precision and coverage before generating idempotent Cypher ingestion pipelines.
- **Use Case 2:** Verify termination bounds on recursive SQL CTE hierarchy queries.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Consume Triples** | Ingest one or more kg_triples/1 streams from upstream harnesses | `raw_triples` | All triple streams validated against kg_triples/1 |
| **Stage 2: Validate Ontology** | Check Gruber clarity, coherence, and naming consistency | `ontology_verdict` | Ontology schema constraints satisfied |
| **Stage 3: Fuse & Verify Queries** | Merge multi-source triples and lint Cypher/recursive SQL CTE bounds | `fused_graph` | Fused graph preserves provenance and termination bounds |
| **Stage 4: Emit Fused Graph** | Emit envelope/1 and fused kg_triples/1 for downstream reasoners | `kg_triples/1` | Canonical evidence_id and fused triples verified |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/kg_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `ingest-triples` | `python .agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py ingest-triples` | Ingest OSINT, RE, GIS, JSONL, or CSV triples into a normalized kg_core.envelope/1. |
| `validate-ontology` | `python .agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py validate-ontology` | Validate an ontology JSON spec against Gruber's 5 criteria and cycle-safe subClassOf rules. |
| `lint-cypher` | `python .agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py lint-cypher` | Lint a Cypher query file for unbounded traversals, MERGE mutations, and injection risks. |
| `verify-sql-cte` | `python .agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py verify-sql-cte` | Audit recursive SQL CTE termination bounds and optionally verify traversal in SQLite :memory:. |
| `fuse` | `python .agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py fuse` | Fuse multiple cross-harness triple feeds while preserving observed vs. inferred provenance. |
| `pack-bundle` | `python .agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py pack-bundle` | Pack verified kg_core.envelope/1 files into a tamper-evident kg_core.bundle/2. |
| `inspect-bundle` | `python .agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py inspect-bundle` | Inspect and verify SHA-256 integrity of a kg_core.bundle/2 file. |
| `export-triples` | `python .agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py export-triples` | Export standardized kg_core.kg_triples/1 JSON from a fused or normalized envelope. |
| `run-pipeline` | `python .agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py run-pipeline` | Run the end-to-end Knowledge Graph pipeline on a manifest. |
| `bitemporal` | `python .agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py bitemporal` | Replay bi-temporal edge events, evaluate dual-axis as-of queries, verify seals & export backward-compatible KG triples. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-ontology-spider` | export-triples -> query-dialog: Execute formal .dialog, SHACL-AF & Laya entropy reasoning over fused triples |
| `<-FEEDS` (`kg_triples/1`) | `harness-agent-reliability` | Fuse harness-agent-reliability triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-arch-modernizer` | Fuse harness-arch-modernizer triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-cloud-k8s` | Ingest infrastructure audit triples into property graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-context-economizer` | Fuse harness-context-economizer triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-data-lakehouse` | Fuse harness-data-lakehouse triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-data-viz` | Fuse `harness-data-viz` statistical findings, correlations, outliers, and entities into Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-docs-architect` | Fuse harness-docs-architect triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-electronics-lab` | Fuse circuit/BOM/resource triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-geospatial-gis` | Fuse spatial GeoJSON entities with external triples |
| `<-FEEDS` (`kg_triples/1`) | `harness-interface-studio` | Fuse `harness-interface-studio` findings into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-kernel-plugin-dev` | Fuse harness-kernel-plugin-dev triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-literature-media-forge` | Fuse harness-literature-media-forge triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-memory-graph` | Fuse harness-memory-graph triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-mind-artifact-miner` | Fuse harness-mind-artifact-miner triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-ml-ops` | Fuse `harness-ml-ops` findings into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-ontology-spider` | Persist reasoned/validated closure triples back to fused KG |
| `<-FEEDS` (`kg_triples/1`) | `harness-osint` | Fuse OSINT entity pivots with cross-domain triples |
| `<-FEEDS` (`kg_triples/1`) | `harness-portal-hub` | Fuse `harness-portal-hub` findings into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-repo-distiller` | Fuse harness-repo-distiller triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-repo-plugin-forge` | Fuse harness-repo-plugin-forge triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-reverse-engineering` | Fuse reconstructed binary call/string triples into KG |
| `<-FEEDS` (`kg_triples/1`) | `harness-runtime-governor` | Fuse harness-runtime-governor triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-security-forensics` | Merge correlated SARIF and AST findings into fused KG |
| `<-FEEDS` (`kg_triples/1`) | `harness-self-evolution` | Fuse harness-self-evolution triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-skill-factory` | Fuse harness-skill-factory triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-stylometry-forensics` | kg-export -> fuse: Fuse authorship, watermark, veracity & contradiction triples into Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-swarm-orchestrator` | Fuse harness-swarm-orchestrator triples into cross-domain Knowledge Graph |
| `<-FEEDS` (`kg_triples/1`) | `harness-ui-ux` | Fuse `harness-ui-ux` pattern, accessibility gate, and design-token findings into Knowledge Graph |

## Anti-Patterns

- **Do NOT use for `k8s_rbac_audit`** — Kubernetes cluster auditing belongs to harness-cloud-k8s. (Delegate to `harness-cloud-k8s`)
- **Do NOT use for `formal_dialog_closure`** — Formal .dialog logic closures and SHACL-AF filtering belong to harness-ontology-spider. (Delegate to `harness-ontology-spider`)

## Mandatory Invariants Checklist

- [ ] **Provenance Preservation**: Never strip source provenance or inferred flags during triple fusion.
- [ ] **Bounded Recursion**: SQL CTE and Cypher queries must declare explicit termination depth limits.

## Declared Limitations & De-Scopes

- **Bi-temporal edges (`_compose.bitemporal`, `kg_core.bitemporal`, `bitemporal`, Trend2 #4 Items 1–2)**: pure-stdlib schema layer (concept mined from `getzep/graphiti`; schema only, no Neo4j/LLM-extraction stack, no code copied). Every edge carries four nullable-with-meaning timestamps (`valid_at`/`invalid_at` for world-truth time; `created_at`/`expired_at` for system belief time) with explicit `bounded | open | unknown` bound states and half-open `[start, end)` semantics (zero-length `[t, t)` is valid as an empty interval active at no instant; strictly inverted intervals rejected). Missing `valid_at` stays `unknown` (never substituted with `created_at`); unknown-timestamp edges are listed explicitly in `unknown_edges`, never silently dropped or included. Timezone-aware ISO-8601 timestamps normalize canonically to UTC `...Z`; naive timestamps, date-only strings, bools, numbers, `NaN`/`Infinity`, huge ints, invalid calendar dates, and future timestamps beyond declared skew are rejected. **Graphiti's "new information wins" automatic invalidation is rejected outright**: bare newer edges coexist as surfaced conflicts until gated invalidation (`reason_class` + `evidence_ref`). No delete operation exists; invalidation rejects already-expired edges and detects/rejects supersede cycles (`A -> B -> A`). `created_at` is governed by `system_now_utc` (backdated caller `created_at` is recorded as `claimed_created_at` with `created_at_backdate_flagged: true`, never used for `as_of_known`). `claimed_status` labels (`current`/`active`/`superseded`) never override derived interval status. Unknown keys (`auto_invalidate`/`new_wins`/`delete_expired`/`assume_valid_from_created`) block; whitespace variants are rejected and case variants stay distinct. Missing `episode_id` or `source_ref` reads `provenance_status: "partial"`. Seals (`btde:`/`btss:`/`btqr:`) are unkeyed SHA-256 tamper-evident checksums, not keyed cryptographic signatures; `verify_as_of_result` re-derives every answer from snapshot edges. `absence_claimable` is strictly `false` always. **KG integration (Item 2)**: `kg_core.graph_fusion` and `kg_core.kg_bundle.export_kg_triples` preserve optional bi-temporal fields (`edge_id`, `edge_digest`, `valid_at`, `invalid_at`, `created_at`, `expired_at`, `derived_status_valid`, `derived_status_known`, `provenance_status`, `superseded_by`, `invalidation_reason`, `absence_claimable`) without breaking existing undated consumers; fixture `harness-knowledge-graph/fixtures/bitemporal_manifest.json` (`conn:knowledge-graph-bitemporal-manifest-json`, generic `Subject-1`/`Case-A` labels); recipe `recipes/bitemporal_kg_chain.json` (`effects_strict: true`, code-derived counts). **Corroboration interplay**: `independent_active_support_edges` excludes expired/superseded edges and all-unknown edges (missing `source_ref`, or missing both `valid_at` and `created_at`; counted in `excluded_all_unknown_count`), groups eligible edges strictly by exact `source_ref`, and collapses conflicting same-source edges into one group with `same_source_conflicts` surfaced; legacy `graph_fusion` single-axis `valid_from`/`valid_to` clamping remains separate (de-scoped from auto-migrating undated edges, which map missing `valid_at` to `unknown`). **Snapshot & ingest hardening (Trend2 #6 Item 0)**: `verify_snapshot` rejects unknown keys, validates every stored edge via full schema/interval/backdate/invalidation re-derivation (never raw `KeyError`), detects dangling `superseded_by` refs, re-derives `conflicts`/`conflict_count`, and supports optional pinned `expected_seal` / `expected_edge_ids` (needed to catch fully re-sealed self-consistent subset snapshots). Pre-expired ingest (`expired_at` / `expired_at_state='bounded'` on `ingest_edge`) is rejected without gated `invalidate_edge` evidence. **Declared limits**: timestamps are claims unless system-stamped (when `system_now_utc` is `null`, `created_at` stays `unknown` and future `valid_at` cannot be skew-checked against a system clock); no automatic semantic contradiction detection beyond exact `(subject, predicate)` differing `object`; migration of existing undated edges = `unknown`, never backfilled.
