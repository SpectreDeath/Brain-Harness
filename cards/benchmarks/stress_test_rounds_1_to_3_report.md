# Spawned Harnesses — Multi-Round Combination & Stress-Test Report (Rounds 1–3)

**Repository:** `d:\GitHub\harnesses` (`spawned-harnesses` branch)  
**Scope:** 12 live multi-harness combination & adversarial stress experiments (Rounds 1–3), live 34-scenario routing benchmark, transport/safety gate testing, fleet-wide `bundle/2` deep-verification audit, and post-Round-3 regression fixes.

---

## 1. Executive Summary & Fleet Coverage Snapshot

Across three progressive test rounds executed in isolated temporary directories, the composition layer proved end-to-end execution across **all `26/26` harnesses**, **all `12` fleet recipes**, **`10` typed interchange ports**, **`57` catalog edges**, live `http` / `mcp` / `acp` transports, pre-flight semantic & kinetic safety gates, and the 34-scenario ontology benchmark.

> [!IMPORTANT]
> **Key Stress-Test Finding & Closed-Loop Remediation:** While every hand-written recipe passed across Rounds 1–3, **Combination 10** (`decide --emit-recipe` → live execution) uncovered a genuine latent checksum mismatch in `harness-portal-hub` (`bundle_id` hashed only `{"harness", "envelopes"}` rather than the full `bundle/2` dict excluding `bundle_id` expected by [_compose/ports.py](../../_compose/ports.py)). A subsequent fleet-wide audit confirmed `22/25` pipeline harnesses passed and isolated the exact same partial-hash pattern in all `3` newly spawned harnesses (`harness-portal-hub`, `harness-ml-ops`, `harness-interface-studio`). All three were fixed and locked down with automated fleet-wide regression tests.

```mermaid
flowchart LR
    r1["Round 1: Peer-to-Peer Mesh & ACP (C1-C4)"] --> r2["Round 2: SARIF, GIS, Hardware & Defense (C5-C8)"]
    r2 --> r3["Round 3: Fleet Saturation, Transports & Benchmark (C9-C12)"]
    r3 --> bug["C10 Fault: Synthesized Portal/MLOps/Iface bundle/2 Mismatch"]
    bug --> fix["Fixed Full-Body SHA-256 + Added 2 Fleet Regression Tests"]
    fix --> ver["Verified: 27 Pytest Cases & Ruff Clean"]
```

### Fleet Totals Verified at Report Close

| Dimension | Measured Count / Score | Verification Source |
| --- | --- | --- |
| Live-executed harnesses | **`26 / 26` (100%)** | Rounds 1–3 recipes + `test_all_26_harnesses_covered_by_executable_recipes` |
| Deep `bundle/2` verification (`*_core`) | **`25 / 25` pipeline harnesses + OSINT `case:`** | `test_all_pipeline_bundles_pass_deep_compose_verification` |
| Supported interchange ports | `10` (`pipeline_report/1`, `bundle/2`, `envelope/1`, `kg_triples/1`, `sarif/2.1.0`, `geojson/1`, `records/1`, `action_proposal/1`, `eval_report/1`, `json/any`) | [_compose/ports.py](../../_compose/ports.py) |
| Catalog connections & recipes | `57` compatible connections / `12` validated recipes | [catalog.json](../../catalog.json) |
| 34-scenario benchmark (`onto_graph_memory`) | **`0.9605` F1**, **`0.0000` OOS violation**, **`1.00` bridge recall**, **`1.00` valid recipe rate** | Combination 12C (`3.75 s`) |

---

## 2. Master Results Matrix (Combinations 1–12)

| Comb. | Round | Target / Workflow Tested | Observed Proof (`compb:` / `act:` / `acp:` / Verdict) | Outcome | Primary Emergent Capability |
| :---: | :---: | --- | --- | :---: | --- |
| **C1** | R1 | [peer_to_peer_typed_mesh.json](../../recipes/peer_to_peer_typed_mesh.json) (`7` steps) | `compb:f8aad7776040499b...` (`verified=True`) | PASS | Direct `records/1`, `action_proposal/1`, & `eval_report/1` fan-out without glue code |
| **C2** | R1 | Semantic refusal propagation (`ontology-spider` → `portal-hub`) | `UNANSWERABLE_REFUSE` → `DENY` | PASS | Upstream semantic block overrides valid caller permissions (`billing:flag`) |
| **C3** | R1 | Live `acp-dispatch` (`portal-hub` → `ml-ops`, `interface-studio`) | `acp:109a7083e389eb29`, `acp:b8a7aacd8f21649f` | PASS | Newly spawned harnesses immediately callable over uniform `acp/1` envelopes |
| **C4** | R1 | `decide_landscape` + 5-check triage across 3 query archetypes | `3/4` triggers vs `0/4` triggers (`recipe_valid=True`) | PASS | Multi-silo synthesis vs. lightweight bypass & non-connected domain scoping |
| **C5** | R2 | Dual-source SARIF convergence ([cloud_security_kg_chain.json](../../recipes/cloud_security_kg_chain.json), [re_security_kg_chain.json](../../recipes/re_security_kg_chain.json)) | `compb:b3d350cebaeea622...`, `compb:d233650a90891393...` | PASS | Unified forensics + KG correlation across K8s configs & ELF binaries |
| **C6** | R2 | Geo-attributed OSINT fusion ([osint_gis_kg_ontology.json](../../recipes/osint_gis_kg_ontology.json)) | `compb:f358efdec849fdcb...` (`verified=True`, `6` steps) | PASS | Evidence → `geojson/1` GIS → `kg_triples/1` communities → `.dialog` reasoning |
| **C7** | R2 | Hardware physics ([electronics_hardware_ont_chain.json](../../recipes/electronics_hardware_ont_chain.json)) + ACP fan-out | `compb:2eef7719241b9475...`, `acp:45b9db35...`, `acp:90071cb9...` | PASS | Deterministic physics (`bode_fc_hz=1593.293`) + dynamic ACP (`memb:`, `archb:`) |
| **C8** | R2 | 3-Layer defense: inhibitory trap, tamper detection & Approval Inbox | Trap pruned; tamper raised `integrity`; `ALLOW_APPROVED` (`act:852b7ab663503668`) | PASS | Defense-in-depth across pre-routing, SHA-256 receipts, & interactive HTTP approvals |
| **C9** | R3 | Remaining `5` fleet recipes (`19` unique harnesses; `26/26` total) | 5× `compb:` verified in `< 1 s` each | PASS | 100% live DAG fleet coverage across code, memory, ML, ops, & fabric clusters |
| **C10** | R3 | Dynamic `decide --emit-recipe` → validate → live execute | Validation passed; run caught `bundle/2` checksum bug | CAUGHT → FIXED | Dynamic pipeline exposed partial-bundle hash in 3 spawned harnesses |
| **C11** | R3 | Live HTTP, SSRF guard, MCP `stdio`, semantic drift, kinetic gate | `127.0.0.1` OK; `169.254.169.254` SSRF blocked; MCP OK; gates enforced | PASS | Strict network confinement, term-certified gating, & tier-enforced `DENY` |
| **C12** | R3 | Negative DAG checks, live `/api/triage`, & 34-scenario benchmark | Cycle/port/harness rejected; `0.9605` F1 / `0.0` OOS (`3.75 s`) | PASS | Pre-execution DAG invariants & `+0.2762` F1 / `-88%` token savings vs BM25 |

---

## 3. Round 1 — Peer-to-Peer Typed Mesh, Refusal Propagation, Live ACP & Triage

### Combination 1 — [peer_to_peer_typed_mesh.json](../../recipes/peer_to_peer_typed_mesh.json)
- **Receipt:** `compb:f8aad7776040499bd8c556bc75864b6d8dee19c02bf8a4509e6bcfb8195c9e59` (`verified=True`, `7` steps)
- **`records/1` fan-out (`harness-portal-hub` → `harness-data-lakehouse` + `harness-ml-ops`):** Without intermediate KG triples or adapter scripts:
  - `harness-data-lakehouse` (`infer-schema`) automatically typed 11 columns across the Acme customer silos: `account_alias` (`string`), `stripe_sub_id` (`string`), `failed_payments` (`integer`), `status` (`string`), `entity` (`string`), `renewal_notice_days` (`integer`), `source_doc` (`string`), `account_id` (`string`), `legal_name` (`string`), `owner` (`string`), `plan` (`string`).
  - `harness-ml-ops` (`plan-dataset`) hashed those identical records into deterministic cohort splits (`ACME-ONT-001`, `rows=3`, `{'train': 3, 'val': 0, 'test': 0}`).
- **`action_proposal/1` (`harness-ontology-spider` → `harness-portal-hub`):** `check-answerable` verified `"which enterprise accounts have failed_payment_count and renewal_notice_days"` as `ANSWERABLE`, emitted `flag_failed_payment`, and `harness-portal-hub` (`eval-action`) sealed `ALLOW_WITH_UNDO` (`audit_id=act:48b0319e35734a2a`).
- **`eval_report/1` (`harness-agent-reliability` → `harness-self-evolution`):** Evaluation telemetry flowed directly into `eval-compass` (`admissible_count=1`).

### Combination 2 — Cross-Harness Semantic Refusal Propagation
- **Input:** Query `"what is our return on ad spend"` with `--propose-action flag_failed_payment` and valid caller permissions (`billing:flag`).
- **Measured result:** Upstream `harness-ontology-spider` emitted `UNANSWERABLE_REFUSE`; downstream `harness-portal-hub` overrode valid caller permissions and returned **`decision: DENY`** (`"Refused by upstream semantic check-answerable gate (UNANSWERABLE_REFUSE)"`).

### Combination 3 — Live ACP Cross-Domain Dispatch (`acp-dispatch`)
`harness-portal-hub` dispatched signed `acp/1` envelopes to the two other newly spawned harnesses:
- **`harness-ml-ops`:** `state=completed`, `task_id=acp:109a7083e389eb29`, `bundle=mlopsb:faa3e82f3745db2a8`, `triples=17`
- **`harness-interface-studio`:** `state=completed`, `task_id=acp:b8a7aacd8f21649f`, `bundle=ifaceb:834755c128c857e2d`, `triples=17`

### Combination 4 — Dynamic Decision + 5-Check Triage

| Query Prompt | Triage Verdict (Triggers) | Selected Harnesses | Recipe Valid | Observation |
| --- | --- | --- | :---: | --- |
| *"connect sqlite and s3 bucket via portal hub, infer-schema in data lakehouse..."* | `ONTOLOGY_RECIPE_RECOMMENDED` (`3/4`) | `['harness-portal-hub', 'harness-data-lakehouse', 'harness-knowledge-graph']` | `True` | Synthesized multi-silo + lakehouse + KG chain |
| *"audit gradio blocks dag and sse cors streaming endpoint alongside mlops vram budget"* | `PLAIN_SEARCH_OK` (`0/4`) | `['harness-interface-studio']` | `True` | Constrained to connected subgraph (`interface-studio` lacks direct peer edge to `ml-ops` outside KG fusion) |
| *"just summarize one local readme file quickly"* | `PLAIN_SEARCH_OK` (`0/4`) | `['harness-portal-hub']` | `True` | Prevented over-composition for a single-file read |

---

## 4. Round 2 — Security Convergence, Geo-OSINT, Hardware Physics & 3-Layer Defense

### Combination 5 — Dual-Source `sarif/2.1.0` Security Convergence
Two independent upstream pipelines—cloud Kubernetes/IaC and binary reverse engineering—both emitted `sarif/2.1.0` payloads that snapped into the same downstream `harness-security-forensics` + `harness-knowledge-graph` correlation stack:
- **Cloud/K8s** ([cloud_security_kg_chain.json](../../recipes/cloud_security_kg_chain.json)): `compb:b3d350cebaeea62222...` (`verified=True`) — `harness-cloud-k8s → harness-security-forensics → harness-cloud-k8s → harness-knowledge-graph → harness-security-forensics`.
- **Reverse Engineering** ([re_security_kg_chain.json](../../recipes/re_security_kg_chain.json)): `compb:d233650a9089139374...` (`verified=True`) — `harness-reverse-engineering (×3) → harness-security-forensics → harness-knowledge-graph`.

### Combination 6 — Geo-Attributed OSINT Fusion ([osint_gis_kg_ontology.json](../../recipes/osint_gis_kg_ontology.json))
- **Receipt:** `compb:f358efdec849fdcbaa...` (`verified=True`, `6` steps)
- **Chain:** `harness-osint(osint_case)` → `harness-geospatial-gis(gis_run)` → `harness-osint(osint_kg)` → `harness-knowledge-graph(kg_fuse)` → `harness-knowledge-graph(kg_export)` → `harness-ontology-spider(ont_reason)`
- **Verified downstream facets:** `kg_fuse` emitted `['fused_graph', 'communities', 'temporal_audit']`; `ont_reason` emitted `['dialog_reasoning']`.

### Combination 7 — Electronics Physics → SHACL + Live ACP Multi-Domain Fan-Out
- **Hardware chain** ([electronics_hardware_ont_chain.json](../../recipes/electronics_hardware_ont_chain.json)): `compb:2eef7719241b9475be...` (`verified=True`), solving deterministic analog/device physics (`bode_fc_hz=1593.293`, `mosfet_region=saturated_fully_enhanced`) before upstream KG/SHACL validation.
- **Concurrent ACP dispatch (`harness-portal-hub`):**
  - → `harness-memory-graph`: `state=completed`, `task_id=acp:45b9db3519c37556`, `bundle=memb:560a1539006825d1b91`
  - → `harness-arch-modernizer`: `state=completed`, `task_id=acp:90071cb98c728950`, `bundle=archb:ae15380af38990bd76`

### Combination 8 — 3-Layer Defense (Inhibitory Trap, Tamper Detection & Approval Inbox)
1. **8A Adversarial Inhibitory Routing Trap:** Prompt `"use osint recon tools to disassemble an ELF firmware binary and run YARA"` baited the keyword `"osint"`. `decide_landscape` selected `['harness-reverse-engineering']` and actively pruned `harness-arch-modernizer`, `harness-context-economizer`, `harness-data-lakehouse`, etc.
2. **8B Receipt Tamper Detection:** Mutating `steps[0]["returncode"] = 99` on Combination 7's receipt triggered `inspect_receipt(..., verify=True)` to raise `ComposeFailure` (`failure_kind=integrity`: `"Composition receipt checksum mismatch"`).
3. **8C Live Dashboard Human Approval Inbox** ([dashboard.py](../../_compose/dashboard.py)): Spun up an ephemeral `ThreadingHTTPServer` on `127.0.0.1:0`. `GET /api/approvals` surfaced pending `issue_refund` (`$450`); `POST /api/approvals/decide` (`approved=True`, `reviewer="lead-engineer"`) returned `decision=ALLOW_APPROVED` with `audit_id=act:852b7ab663503668`.

---

## 5. Round 3 — Fleet Saturation, Dynamic Synthesis Stress, Live Transports & Benchmark

### Combination 9 — Remaining 5 Fleet Recipes (`19` Unique Harnesses; `26/26` Live Total)

| Recipe | Steps | Runtime | Receipt ID (`verified=True`) | Execution Chain | End Step Facets |
| --- | :---: | :---: | --- | --- | --- |
| [agent_governance_eval_loop.json](../../recipes/agent_governance_eval_loop.json) | 6 | `974.3 ms` | `compb:cc5b07b5b7801a2bda12...` | `agent-reliability → runtime-governor → context-economizer → self-evolution → swarm-orchestrator → knowledge-graph` | `fused_graph`, `communities`, `temporal_audit` |
| [code_arch_kpd_docs_chain.json](../../recipes/code_arch_kpd_docs_chain.json) | 6 | `992.5 ms` | `compb:f9cb87ead82f62aedd92...` | `arch-modernizer → kernel-plugin-dev → docs-architect → knowledge-graph (×2) → ontology-spider` | `dialog_reasoning` |
| [ml_interface_kg_audit.json](../../recipes/ml_interface_kg_audit.json) | 5 | `823.1 ms` | `compb:bffbeb045e70858ab4d5...` | `ml-ops → interface-studio → knowledge-graph (×2) → ontology-spider` | `shacl_af_filter` |
| [memory_literature_ont_audit.json](../../recipes/memory_literature_ont_audit.json) | 6 | `969.8 ms` | `compb:7c783bea39c83ada9434...` | `memory-graph → mind-artifact-miner → literature-media-forge → knowledge-graph (×2) → ontology-spider` | `provo_named_graphs` |
| [cluster3_knowledge_fabric.json](../../recipes/cluster3_knowledge_fabric.json) | 6 | `965.4 ms` | `compb:f8282f44ff9b4a39c53b...` | `docs-architect → data-lakehouse → skill-factory → repo-distiller → repo-plugin-forge → knowledge-graph` | `fused_graph`, `communities`, `temporal_audit` |

### Combination 10 — Dynamic `decide --emit-recipe` → Live Execution (**Bug Discovery**)
- **Goal:** `"ingest customer records from portal hub, fuse into knowledge graph, and validate SHACL ontology"`
- **Synthesized 5-step DAG (`recipe_valid=True`):** `step_1_portal_hub` → `step_2_knowledge_graph` → `step_2_knowledge_graph_export` → `step_2_knowledge_graph_triples` → `step_3_ontology_spider`.
- **Live execution failure:** `run_recipe` aborted at step 1 with:
  `ComposeFailure: Bundle checksum mismatch in step_1_portal_hub:bundle`
- **Root-cause differential:** Hand-crafted [portal_hub_data_kg_pipeline.json](../../recipes/portal_hub_data_kg_pipeline.json) only extracted `kg_triples`, whereas the synthesizer extracted both `bundle` (`bundle/2`) and `kg_triples` (`kg_triples/1`). `_compose/ports.py` verifies `bundle/2` checksums over the entire bundle dictionary excluding `bundle_id`, while the 3 new harnesses hashed only `{"harness": ..., "envelopes": ...}`.

### Combination 11 — Live Transports, SSRF Guard, MCP `stdio`, Semantic & Kinetic Gates
- **11A Loopback HTTP Fetch (`fetch_http_readonly`):** Queried an ephemeral `127.0.0.1` HTTP endpoint with explicit `allow_hosts=["127.0.0.1"]` → returned verified `portal_core.envelope/1` (`http_fetch: available`).
- **11B SSRF Non-Public IP Guard:** Requested AWS IMDS endpoint `http://169.254.169.254/latest/meta-data/` → blocked immediately with `TargetFailure: SSRF guard blocked non-public IP '169.254.169.254'`.
- **11C Live MCP `stdio` JSON-RPC Round-Trip (`call_mcp_live`):** Spawned a live JSON-RPC subprocess over `stdio`, called `tools/list`, and sealed `portal_core.envelope/1` (`mcp_live_call: available`).
- **11D Semantic Gate & Schema Drift Audit (`check_answerable`, `audit_certified_ontology` on [acme_mvo_ontology.json](../../harness-ontology-spider/fixtures/acme_mvo_ontology.json)):**
  - Certified query (*"Which `active_enterprise_account` has `failed_payment_count > 0` within `renewal_notice_days`?"*) → **`ANSWERABLE`** (3/3 certified terms matched).
  - Plausible uncertified query (*"What is total ARR by customer segment?"*) → **`UNANSWERABLE_REFUSE`**.
  - Fabricated terms (`quantum_synergy_score`, `mars_colony`) → **`UNANSWERABLE_REFUSE`** with explicit `missing_terms: ["mars_colony", "quantum_synergy_score"]`.
  - Poisoned schema drift audit → detected `4` drifted columns (`acme_billing.failed_payments`, `acme_contract.renewal_notice_days`, `acme_crm.legal_name`, `acme_crm.plan`, `valid=False`).
- **11E Kinetic Action Gate (`evaluate_kinetic_action` on [acme_kinetic_catalog.json](../../harness-portal-hub/fixtures/acme_silos/acme_kinetic_catalog.json)):**
  - Over-limit `issue_refund` (`$50,000`) → **`DENY`** (`risk_tier: "human_approval_gate"`).
  - Unregistered `drop_database` → **`DENY`** (`risk_tier: "unknown"`).

### Combination 12 — Negative DAG Validation, Live `/api/triage`, & 34-Scenario Benchmark

#### 12A Negative Pre-Flight DAG Guards (`validate_recipe`)
- **Cyclic dependency graph (`a ↔ b`):** `ComposeFailure: Cycle detected in composition recipe steps`
- **Port mismatch (`geojson/1` → `sarif/2.1.0`):** `ComposeFailure: Incompatible port 'geojson/1' from g.stdout to harness-security-forensics`
- **Unknown harness (`harness-does-not-exist`):** `ComposeFailure: Unknown harness 'harness-does-not-exist' in step 'u'`

#### 12B Live Dashboard `POST /api/triage`
- `"format a single markdown README file"` → `PLAIN_SEARCH_OK` (`0/4` triggers, `['harness-portal-hub']`)
- `"reconcile conflicting customer ARR definitions across Salesforce CRM, Stripe billing, and Snowflake ERP..."` → `ONTOLOGY_RECIPE_RECOMMENDED` (`2/4` triggers, `['harness-ontology-spider', 'harness-portal-hub']`)

#### 12C Full 34-Scenario Benchmark (`evaluate_scenario_pack`, `3.75 s` runtime)

| Strategy | F1 | Precision | Recall | OOS Violation | Bridge Recall | Valid Recipe Rate | Mean Tokens | Mean Latency |
| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `md_grep` | `0.5373` | `0.5000` | `0.6471` | `0.1471` | `0.20` | `0.00` | `40,875.0` | `52.07 ms` |
| `md_bm25` | `0.6843` | `0.6226` | `0.8431` | `0.2059` | `0.20` | `0.00` | `51,123.0` | `18.96 ms` |
| `onto_graph_decision` | `0.9360` | `0.9608` | `0.9412` | **`0.0000`** | **`1.00`** | **`1.00`** | **`5,764.0`** | **`15.46 ms`** |
| `onto_graph_memory` | **`0.9605`** | **`0.9706`** | **`0.9706`** | **`0.0000`** | **`1.00`** | **`1.00`** | `5,889.7` | `15.69 ms` |

**F1 & Out-of-Scope Breakdown by Scenario Category:**

| Category (`count`) | `md_grep` F1 (OOS) | `md_bm25` F1 (OOS) | `onto_graph_decision` F1 (OOS) | `onto_graph_memory` F1 (OOS) |
| --- | :---: | :---: | :---: | :---: |
| `boundary_trap` (`8`) | `0.4167` (`0.625`) | `0.6667` (`0.750`) | **`1.0000`** (`0.000`) | **`1.0000`** (`0.000`) |
| `executable_wiring` (`10`) | `0.6000` (`0.000`) | `0.7334` (`0.000`) | `0.8867` (`0.000`) | **`0.9200`** (`0.000`) |
| `memory_disambiguation` (`4`) | `0.4167` (`0.000`) | `0.5833` (`0.000`) | `0.7893` (`0.000`) | **`0.9143`** (`0.000`) |
| `multi_hop_bridge` (`7`) | `0.7524` (`0.000`) | `0.8000` (`0.000`) | **`0.9714`** (`0.000`) | **`0.9714`** (`0.000`) |
| `taxonomy_abstraction` (`5`) | `0.4000` (`0.000`) | `0.5334` (`0.200`) | **`1.0000`** (`0.000`) | **`1.0000`** (`0.000`) |

> [!TIP]
> Compared against `md_bm25`, `onto_graph_memory` delivers **`+0.2762` F1** (`0.9605` vs `0.6843`), eliminates all boundary-trap leakage (`0.00` vs `0.75` OOS violation), achieves **`1.00` valid executable recipe synthesis** (vs `0.00`), and reduces prompt token footprint by **`88.5%`** (`5,890` vs `51,123` tokens).

---

## 6. Post-Round-3 Remediation & Verification Summary

### Remediated Files & Regression Tests (`spawned-harnesses`)
1. **[harness-portal-hub/_tools/portal_core/pipeline.py](../../harness-portal-hub/_tools/portal_core/pipeline.py)** — Updated `verify_bundle` and `run_pipeline` to compute `portalb:<sha256>` over the full bundle dictionary excluding `bundle_id`.
2. **[harness-ml-ops/_tools/mlops_core/pipeline.py](../../harness-ml-ops/_tools/mlops_core/pipeline.py)** — Updated `verify_bundle` and `run_pipeline` for full-body `mlopsb:<sha256>` hashing.
3. **[harness-interface-studio/_tools/iface_core/pipeline.py](../../harness-interface-studio/_tools/iface_core/pipeline.py)** — Updated `verify_bundle` and `run_pipeline` for full-body `ifaceb:<sha256>` hashing.
4. **[tests/test_meta_harness_compose.py](../../tests/test_meta_harness_compose.py)** — Added:
   - `test_all_pipeline_bundles_pass_deep_compose_verification`: runs standalone pipeline/bundle CLIs across `>= 25` harnesses and enforces `verify_artifact_schema(..., "bundle/2", deep_verify=True)`.
   - `test_decide_emitted_portal_kg_ontology_recipe_executes_cleanly`: synthesizes the C10 `portal-hub → knowledge-graph → ontology-spider` DAG via `decide_landscape(..., emit_recipe=True)`, validates it, runs it end-to-end, and verifies the resulting `compb:` receipt.

### Post-Fix Verification Output (`pytest` + `ruff`)
- `pytest -q -p no:cacheprovider harness-portal-hub/tests`: **9 passed** (`3.88 s`)
- `pytest -q -p no:cacheprovider harness-ml-ops/tests`: **6 passed** (`1.23 s`)
- `pytest -q -p no:cacheprovider harness-interface-studio/tests`: **6 passed** (`1.31 s`)
- `pytest -q -p no:cacheprovider tests/test_meta_harness_compose.py`: **6 passed** (`14.07 s`)
- `ruff check` on all 4 modified Python files: **All checks passed**

### Architectural Strengths & Observed Opportunities
- **End-to-end typed composition works at fleet scale:** Typed ports (`records/1`, `action_proposal/1`, `eval_report/1`, `kg_triples/1`, `sarif/2.1.0`, `geojson/1`, `bundle/2`) enable zero-glue multi-domain composition across all 26 harnesses with cryptographic receipts at every hop.
- **Safety boundaries compose across harnesses:** Upstream `UNANSWERABLE_REFUSE` automatically forces downstream kinetic `DENY`, SSRF non-public IP guards isolate live transports, and the Approval Inbox closes the loop for high-risk mutations.
- **Opportunity surfaced in C4 (`gradio` + `mlops` prompt):** Harnesses without a direct typed edge (`harness-interface-studio` + `harness-ml-ops`) are conservatively narrowed to a single harness during `decide_landscape` unless routed through a hub (`harness-knowledge-graph` as in [ml_interface_kg_audit.json](../../recipes/ml_interface_kg_audit.json)) or invoked dynamically via `acp-dispatch` as shown in C3.
- **Note on multi-harness pytest runs:** Running multiple `harness-*/tests` paths in one `pytest` invocation hits module basename collisions on `tests/test_skills_smoke.py`; running per-harness or using `--import-mode=importlib` avoids collection conflicts.
