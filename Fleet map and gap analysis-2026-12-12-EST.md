# Fleet map and gap analysis — spawned harnesses

Read at branch head `2a94ca2` (2026-12-12) from `cards/*.md` frontmatter and
`catalog.json`. Counts below are computed from those files, not from the
dashboard. Where the two disagree, that is flagged as a gap to reconcile.

Prime spawns mini harnesses that connect together, and to anything else.
This document maps what the 26 spawned harnesses do, how chains flow through
them today, and where the web has holes a new base piece could fill.

## The fleet, grouped by function

### Connect and ingest

- **harness-portal-hub** (`portal_and_connectors`) — single universal
  connector hub: read-only ingestion across local storage, synced cloud
  drives, SQLite and external database/cloud-silo connectors, MCP JSON-RPC
  server/sidecar/gateway bridges, ACP/A2A agent handoffs sealed into
  `ev:<sha256>` and `portalb:<sha256>`. Sole producer of `records/1`;
  consumes `action_proposal/1`.
- **harness-osint** (`open_source_intelligence`) — passive investigations:
  DNS/RDAP/CT recon, media EXIF, managed cases with hash-chained custody,
  cloud storage linking, VirusTotal enrichment, ACH matrices, Isnad export.
  Produces `geojson/1`.
- **harness-data-lakehouse** (`data_engineering`) — Medallion data contracts,
  tabular profiling, SQL reporting DAG verification, PII column detection.
  Consumes `records/1`.
- **harness-repo-distiller** (`knowledge_distillation`) — ingests external
  repositories and session trajectories in isolation, verbatim-quote
  verification, stages Knowledge Items for reviewed adoption.
- **harness-literature-media-forge** (`knowledge_distillation`) — distills
  books, papers, lectures, and transcripts into agent skills and
  isnad-verified Knowledge Vault items.
- **harness-mind-artifact-miner** (`memory_and_epistemics`) — mines foreign
  IDE brains, conversation artifacts, and temp sandboxes into engineering
  rubrics.

### Reason and remember

- **harness-knowledge-graph** (`data_engineering`) — triple fusion, Gruber
  ontology validation, Cypher linting, property-graph ingestion. Consumes
  `kg_triples/1`.
- **harness-ontology-spider** (`ontology_reasoning`) — .dialog/Prolog closure,
  SHACL policy filtering, Laya entropy ranking, PROV-O explainability,
  bi-temporal as-of queries, semantic answerability gate. Consumes
  `kg_triples/1`; sole producer of `action_proposal/1`.
- **harness-memory-graph** (`memory_and_epistemics`) — working-memory
  retention, bi-temporal normalization, MinHash/LSH dedup, RRF/MMR reranking,
  epistemic promotion lifecycle.

### Build and audit

- **harness-arch-modernizer** (`architecture`) — causal DAG seam mapping,
  monolith split planning, blast-radius analysis.
- **harness-kernel-plugin-dev** (`software_engineering`) — ServiceKey IoC DAG
  audit, AST mirror parity, plugin contract verification, shift-left gates.
- **harness-repo-plugin-forge** (`plugin_engineering`) — 4-axis repo audits,
  sandboxed HarnessPlugin scaffolding, zero-fork config bounds.
- **harness-docs-architect** (`developer_experience`) — AST-to-docs sync,
  Diataxis/OpenAPI lint, diagram topology checks.
- **harness-context-economizer** (`context_engineering`) — prompt budget
  audit, token compression, link/collision scan over AGENTS.md and skills.
- **harness-skill-factory** (`meta_skills`) — designs and statistically
  assures new skills before proposing admission into Prime.

### Run and govern agents

- **harness-runtime-governor** (`agent_orchestration`) — terminal agent loop
  governance, permission tiers, symlink sandboxes, antagonistic review gates.
- **harness-swarm-orchestrator** (`agent_orchestration`) — parallel worktree
  coordination, turn queues, consensus voting, Byzantine fault tolerance.
- **harness-agent-reliability** (`agent_orchestration`) — reliability scoring,
  LLM eval gates, calibration, release gates. Sole producer of
  `eval_report/1`.
- **harness-self-evolution** (`agent_orchestration`) — harness diagnostics,
  evolutionary loops, endogenous reflection. Consumes `eval_report/1`.

### Domain specialists

- **harness-reverse-engineering** (`reverse_engineering`) — passive binary /
  firmware / APK / WASM dissection, reconstruction obligation proofs.
  Produces `sarif/2.1.0`, `envelope/1`.
- **harness-security-forensics** (`security_and_forensics`) — commit-history
  triage, SARIF correlation, AST taint scanning, passive network evidence.
  Consumes and produces `sarif/2.1.0`.
- **harness-electronics-lab** (`electronics_engineering`) — circuit MNA
  simulation, schematic ERC, PCB/BOM DFM, USB/Bluetooth/Wi-Fi device bridges.
- **harness-geospatial-gis** (`geospatial_and_osint`) — GIS engine routing,
  CRS projection safety, hazard simulation. Consumes/produces `geojson/1`.
- **harness-cloud-k8s** (`infra_and_cloud`) — manifest drift, RBAC audit,
  sandboxing controls. Produces `sarif/2.1.0`.
- **harness-ml-ops** (`machine_learning`) — ML pipeline construction and
  verification: backprop grad checks, sparse attention bounds, survival
  analysis, dataset shard planning. Consumes `records/1`.
- **harness-interface-studio** (`interface_engineering`) — headless UI
  primitives, ARIA/SSR/RTL contracts, Gradio DAG validation, streaming
  endpoint guards.

## How chains flow today

Every harness produces `kg_triples/1`, and exactly two consume it:
harness-knowledge-graph and harness-ontology-spider. The web converges on
the ontology layer. Catalog connections: 57, matching the dashboard's snap
edge count.

Two closed loops exist:

- **Reasoning proposes, hub acts.** harness-ontology-spider is the sole
  producer of `action_proposal/1`; harness-portal-hub is the sole consumer,
  acting through the Kinetic Typed Action Gate.
- **Evaluation feeds evolution.** harness-agent-reliability is the sole
  producer of `eval_report/1`; harness-self-evolution is the sole consumer.

Data enters through the ingestion group and reaches typed consumers narrowly:
`records/1` has one producer (portal-hub) and two consumers (data-lakehouse,
ml-ops). Everything else enters a chain as `json/any` or exits as
`kg_triples/1`.

## Port matrix (computed from cards)

| Port | Producers | Consumers |
|---|---:|---:|
| `json/any` | 0 | 26 |
| `kg_triples/1` | 26 | 2 |
| `bundle/2` | 26 | 0 |
| `pipeline_report/1` | 25 | 0 |
| `envelope/1` | 7 | 0 |
| `sarif/2.1.0` | 3 | 1 |
| `geojson/1` | 2 | 1 |
| `records/1` | 1 | 2 |
| `action_proposal/1` | 1 | 1 |
| `eval_report/1` | 1 | 1 |

18 of 26 harnesses consume only `json/any`. Typed peer-to-peer chains are
the exception; spokes into the ontology sinks are the norm.

## Gaps

Grounded in the port matrix, delegation web, and counts above. Domain
observations are labeled as such.

1. **`envelope/1` has 7 producers and no consumer.** Sealed evidence
   envelopes are emitted by interface-studio, knowledge-graph, ml-ops,
   ontology-spider, portal-hub, reverse-engineering, and
   security-forensics — and nothing in the fleet opens one. If a chain should
   verify, route, or react to a sealed envelope, there is no port path.
2. **`bundle/2` and `pipeline_report/1` are terminal.** 26 and 25 producers,
   zero consumers. That may be by design (receipts for humans and the
   dashboard), but it means no harness can chain off another harness's
   finished bundle or report — only off its triples.
3. **`records/1` has a single source.** Only portal-hub produces it;
   data-lakehouse and ml-ops consume it. OSInt captures, repo-distiller
   output, and literature distillations enter chains as `json/any`, not as
   governed records, so they skip the lakehouse contract layer.
4. **18 harnesses consume only `json/any`.** Their inputs are untyped, so
   the DAG synthesizer cannot distinguish a good predecessor from a merely
   compatible one for most of the fleet.
5. **Six harnesses are never delegated to:** docs-architect,
   kernel-plugin-dev, osint, portal-hub, repo-distiller, runtime-governor.
   All delegate targets exist; the web simply never routes to these six.
   Portal-hub and osint are the notable ones — the hub is reached implicitly,
   and investigations are only ever a starting point, never a delegate.
6. **Capability count discrepancy.** Cards sum to 151 capabilities; the
   dashboard shows 186. One of the two counts something the other does not.
   Reconcile before either number is cited.
7. **Domain observation:** no harness owns finance, messaging/comms,
   scheduling, or health data. Those domains enter only through portal-hub's
   generic ingestion, with no domain contracts, invariants, or epistemic
   stance of their own.

## Gap candidates — shortlists

Per the checkpoint size rule: pick 1 from each shortlist.

### Shortlist A — port gaps

- A1. An `envelope/1` consumer: verify/route sealed evidence inside the fleet.
- A2. A `bundle/2` consumer: chains that react to finished bundles.
- A3. A second `records/1` producer (osint or repo-distiller emitting governed records).
- A4. Typed consumes for the 18 `json/any`-only harnesses, starting with the ingestion group.
- A5. A `pipeline_report/1` consumer: report-driven follow-up chains.

### Shortlist B — coverage gaps

- B1. Delegation routes into portal-hub and osint, or a written decision that they are entry-only.
- B2. Reconcile the 151 vs 186 capability count and derive it from one source.
- B3. A finance-domain harness (contracts and invariants for money data).
- B4. A comms/messaging harness (threads as records, not raw JSON).
- B5. A scheduling/calendar harness (time as a typed port).

Nothing here is applied. Each pick becomes its own plan before any spawn.
