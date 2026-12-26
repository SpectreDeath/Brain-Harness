---
schema: "harness_card/1"
name: "harness-context-economizer"
domain: "context_engineering"
icm_form: "context_map"
version: "1.0.0"
cli: ".agents/skills/token-economizer/scripts/ctx_cli.py"
capabilities: ["prompt_budget_audit", "token_compression", "bloat_detection", "link_collision_scan", "smartcrusher_pruning", "content_addressed_prefix_calltrace", "transactional_transcript_last_good", "overflow_only_compaction"]
requires_ports: ["json/any"]
provides_ports: ["pipeline_report/1", "bundle/2", "kg_triples/1"]
snap_targets: ["harness-knowledge-graph", "harness-ontology-spider"]
delegates_to: ["harness-data-lakehouse", "harness-reverse-engineering"]
invariants: ["Rule 11 Ceiling", "Lossless Invariants"]
---

```ascii
┌─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│ SKILL: harness-context-economizer                                                                                                                       │
│ Category: context_engineering                                                                                                                           │
│ Version: 1.0.0                                                                                                                                          │
│ Invocation: python .agents/skills/token-economizer/scripts/ctx_cli.py                                                                                   │
│ Triggers: "tokens", "context", "compression", "smartcrusher", "repomap", "budget", "agents"                                                             │
│ Requires: "json/any"                                                                                                                                    │
│ Provides: "pipeline_report/1", "bundle/2", "kg_triples/1"                                                                                               │
│ Target: Audit AGENTS.md, skills, and documentation surfaces for prompt bloat, link drift, and multi-layer rule collisions prior to spawning or release. │
└─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘
```

# Context & Token Economy Auditor Harness (`harness-context-economizer`) — Landscape Card

## Mission & Epistemic Stance

- **Purpose:** Audit AGENTS.md, skills, and documentation surfaces for prompt bloat, link drift, and multi-layer rule collisions prior to spawning or release.
- **Epistemic Stance:** Byte/token conservation: measure exact cold-read character and token footprints and strip redundant context without breaking invariants.
- **ICM Form:** `context_map` | **Core Package:** `ctx_core`

### Use Cases

- **Use Case 1:** Audit AGENTS.md line caps, Rule 44 skill description budgets, and relative documentation links across domain boundaries.
- **Use Case 2:** Profile high-token tool observations and compress multi-turn context payloads deterministically.

## Stage Progression Table

| Stage | Core Responsibility | Primary Artifact | Completion Gate |
|---|---|---|---|
| **Stage 1: Measure Footprint** | Measure line counts and token budgets across instruction surfaces | `budget_report` | Token counts computed per surface |
| **Stage 2: Detect Collisions** | Identify duplicate directives and bloated logs | `collision_map` | Rule collisions and heavy payloads isolated |
| **Stage 3: Compress Context** | Apply deterministic deduplication and log crushing | `compressed_bundle` | Target stays within token budget without losing critical rules |
| **Stage 4: Export Telemetry** | Emit pipeline_report/1 and kg_triples/1 | `kg_triples/1` | Compression ratio and provenance sealed |

## Agent CLI & Tool Surface

Entrypoint: `python .agents/skills/token-economizer/scripts/ctx_cli.py`

| Command | Default / Inputs | Behavior |
|---|---|---|
| *default* | `run-pipeline fixtures/ctx_manifest.json --detail complete` | Emits `pipeline_report/1` |
| `audit-budgets` | `python .agents/skills/token-economizer/scripts/ctx_cli.py audit-budgets` | Audit AGENTS.md line cap, Rule 44 skill description budgets & markdown links. |
| `compress` | `python .agents/skills/token-economizer/scripts/ctx_cli.py compress` | Compress a verbose tool log deterministically using SmartCrusher. |
| `inspect-bundle` | `python .agents/skills/token-economizer/scripts/ctx_cli.py inspect-bundle` | Verify bundle/2 schema, digest, and facet integrity. |
| `kg-export` | `python .agents/skills/token-economizer/scripts/ctx_cli.py kg-export` | Export bundle/2 facts as typed kg_triples/1 records. |
| `run-pipeline` | `python .agents/skills/token-economizer/scripts/ctx_cli.py run-pipeline` | Run the end-to-end context-economizer pipeline. |
| `trace-record` | `python .agents/skills/token-economizer/scripts/ctx_cli.py trace-record` | Append a content-addressed prefix-delta request record outside the workspace. |
| `trace-verify` | `python .agents/skills/token-economizer/scripts/ctx_cli.py trace-verify` | Rebuild recorded request SEQ_NUM from prefix deltas and verify byte SHA-256. |
| `transcript-edit` | `python .agents/skills/token-economizer/scripts/ctx_cli.py transcript-edit` | Manage transactional transcript self-edits and last_good rollback checkpoints. |
| `compaction-plan` | `python .agents/skills/token-economizer/scripts/ctx_cli.py compaction-plan` | Plan overflow-only compaction (leaving model self-management intact below threshold). |
| `filter-output` | `python .agents/skills/token-economizer/scripts/ctx_cli.py filter-output` | Semantically filter terminal stdout (wrap or pipe mode) with exit-code passthrough and byte-measured receipt. |
| `residency-plan` | `python .agents/skills/token-economizer/scripts/ctx_cli.py residency-plan` | Plan measured working-set residency under hard tier budgets across context_economizer and knowledge_image_mount surfaces. |
| `slot-protect` | `python .agents/skills/token-economizer/scripts/ctx_cli.py slot-protect` | Evaluate side-request slot protection and shared-prefix batching across context_economizer and patchbay_session_graph surfaces with source-rederived KG export. |

## Snap-Together Protocol

| Edge & Port | Peer Harness | Condition & Handshake |
|---|---|---|
| `->FEEDS` (`kg_triples/1`) | `harness-knowledge-graph` | kg-export -> fuse: Fuse harness-context-economizer triples into cross-domain Knowledge Graph |
| `->COMPLEMENTS` (`kg_triples/1`) | `harness-ontology-spider` | kg-export -> query-dialog: Audit harness-context-economizer triples with SHACL-AF / PROV-O ontology policies |

## Anti-Patterns

- **Do NOT use for `bigquery_etl`** — BigQuery ETL and Medallion data contracts belong to harness-data-lakehouse. (Delegate to `harness-data-lakehouse`)
- **Do NOT use for `binary_disassembly`** — Binary reverse engineering belongs to harness-reverse-engineering. (Delegate to `harness-reverse-engineering`)

## Mandatory Invariants Checklist

- [ ] **Rule 11 Ceiling**: Preserve instruction files under target line/token budgets.
- [ ] **Lossless Invariants**: Compression must never strip safety boundaries or redaction rules.
- **Residency planner (`_compose.residency_planner`, `ctx_core.residency_planner`, `residency-plan`, Strata #1 Items 1–2 + Item 0 residuals)**: pure-stdlib measured working-set planner under hard `hot`/`warm`/`cold` tier budgets (concept mined from `Niko1221/Strata`; no code copied, no new dependencies, no engine adopted). Admission is strictly within tier budget; every eviction emits a receipt (`item_id`, `from_tier`, `to_tier`, `reason`, measured `last_use_step`/`hit_count`/`decay_score`). Hit/miss accounting replays access events strictly in increasing step order with bounded gap (`MAX_ACCESS_STEP_GAP=10000`, `decay ** delta` per step delta, `last_use_step` never regresses, never trusts supplied counts); `tier_stats` accounts misses honestly per tier (hot hits are not warm/cold misses; empty tiers report 0 misses). Every miss reads `miss_status="unknown"` and `absence_claimable: false` on every record, eviction, and verdict. Bounded adaptation knobs (`adapt_every`, `adapt_swaps`, `decay`, `max_pinned_share` ceiling `0.50`) with declared `adaptation_mode: "off"|"on"` (null policy never weaker than bounded defaults; `adaptation_mode="on"` with `adapt_swaps=0` reads `partial` with `adaptation_no_op_swaps_zero`); adaptation that lowers hit rate vs the static baseline on the same trace reads `verdict="degraded_regressed"`, `adaptation_regressed=true`, `recommended_action="disable_adaptation"`. Persisted profiles (`rspp:`) are recorded claims with provenance (`profile_is_claim_not_truth: true`); profile score seeding is normalized and capped at `PROFILE_SEED_SCORE_CAP=1.0`; stale, future-dated (`created_at_utc` or `provenance.recorded_at_utc`), or ghost-item profiles never read `fresh`/`planned`; cross-surface/cross-fleet replays reject. Duplicate `content_digest` and cross-surface `source_surface` surface as contradictions; missing `tier_budgets` still validates `items`/`access_events`/`profile` shape. Shape governs over favourable labels (`clean`/`verified`/`full`/`latest`/`safe`/`hot`/`pinned`); unknown policy/manifest/case keys (`pin_all`/`ignore_budget`/`trust_profile`/`disable_eviction`) and duplicate `case_id`s block at both core and wrapper levels with strict types (no `str()` coercion). KG export (`export_residency_kg_triples`) verifies seal + internal count/tier/verdict consistency (and source re-derivation when supplied, emitting `residency_export_verification`) and raises `ResidencyPlannerFailure` on forged/minimal/missing-seal plans. **Integration (Item 2)**: wires 2 offline surfaces — `context_economizer` and verified read-only `knowledge_image_mount` (preserving `claim_proven: false` and `absence_claimable: false`); fixture `harness-context-economizer/fixtures/residency_manifest.json` (`conn:context-economizer-residency-manifest-json`, generic `Case-A`/`Subject-1` labels, 7 cases); recipe `recipes/residency_planner_kg_chain.json` (`effects_strict: true`, code-derived counts, verbatim tier/hit/miss/eviction/regression KG triples). **Declared limitations**: unkeyed SHA-256 seals (`rspp:`/`rspl:`) are tamper-evident checksums, not keyed signatures (`verify_plan_receipt` re-derives from source records); recorded profiles are claims, not attestation; item cost is unbudgeted metadata only (`cost_accounting='unbudgeted_item_cost_metadata_only'`); offline/fixture scope only; de-scoped (unwired) surfaces: `skill_runtime_loader`, `live_drive_archive_tier`, `live_model_kv_cache`.
- **Side-request slot protection & shared-prefix batching (`_compose.slot_protection`, `ctx_core.slot_protection`, `slot-protect`, Strata #3 Items 1–2 + Item 0 residuals)**: pure-stdlib context slot protection and shared-prefix batching core (concept mined from `Niko1221/Strata`; no code copied, no new dependencies, no engine adopted). Declares protected `main` (slot 0 analogue) and isolated `side` context slots with bounded integer capacities (`1..10000000`, duplicate `slot_id`s rejected). Initial residents are bounded against earliest request step (`last_use_step <= min_req_step`, rejecting future-step resident claims with `future_resident_step`) and hit-count ceiling (`MAX_INITIAL_RESIDENT_HIT_COUNT=64`, seed score capped at `MAX_INITIAL_RESIDENT_SEED_SCORE=16.0`, rejecting `implausible_resident_hit_count`); side-class initial residents in a `main` slot (or main-class in a `side` slot) surface named contradictions (`side_resident_occupying_main_slot`) and never read clean `protected` (`verdict="partial"` across core, KG export, and projections). Side requests (titles, summaries, triage, safety checks) route strictly to `side` slots by shape and never evict the `main` resident set (`main_evictions_by_side == 0`); side slot overflow evicts strictly within `side` slots with receipts (never spills into `main`). Main-slot eviction occurs only via main-tier policy (`strata1_residency` using Strata #1 `_compose.residency_planner` decay/LRU ranking when available, or `lru_main_only`) triggered strictly by main-tier traffic, protecting large recent main chat in primary `slot-0`. Parallel shared-prefix batches (`batch_id` + same `step` + `prefix_id` + `sha256:` `prefix_digest` + `shared_prefix_tokens >= min_shared_prefix_tokens`) pay the shared prefix strictly once (never double-counted, never zero-counted) with derived `unbatched_total_tokens`, `batched_total_tokens`, `saved_tokens`, and `per_step_shared_share` (duplicate `session_id`/`step_content_digest` rejected; rejected steps never inflate denominator). Shape governs over label: oversize `side`-labelled payloads (`payload_tokens > side_max_payload_tokens` or `turn_count > side_max_turns`) reclassify to `main`; `main`-labelled side payloads are denied main protection and route to `side`, with contradiction named. Slot misses read `miss_status="unknown"` and unresolved/lookup misses read `verdict="partial"`; missing/empty inputs read `unknown`/`incomplete`; stale records read `stale`. Policy floors block unknown keys (`evict_main`/`share_all`/`ignore_slots`), null policy fields, bool-as-int, string-bools, non-finite floats, huge ints (`10**400`), and contradictory bounds; `policy=None` applies bounded defaults. Unkeyed SHA-256 seals (`slrq:`/`slev:`) are tamper-evident checksums, not keyed signatures; `verify_evaluation_receipt` and `export_slot_protection_kg_triples` verify seal + internal invariants (and source re-derivation when supplied, emitting `slot_protection_export_verification: "source_rederived"`; calling `verify_evaluation_receipt` without source records on an internally valid report returns `verified=False, verdict="unknown", verification_mode="unverifiable_no_source_records"`) and raise `SlotProtectionFailure` on missing-seal, forged, or re-sealed disagreements (never raw `KeyError`). **Integration (Item 2)**: wires 2 offline surfaces — `context_economizer` (budget/shared-prefix projection + Strata #1 main-tier policy) and `patchbay_session_graph` (inert `gov_core.patchbay_graph/1` ingestion + slot/batch annotations); strict wrapper manifest rejects unknown manifest/case keys, duplicate `case_id`s, unsupported surfaces, and wrong types (no `str()` coercion); fixture `harness-context-economizer/fixtures/slot_protection_manifest.json` (`conn:context-economizer-slot-protection-manifest-json`, generic `Case-A`/`Subject-1` labels, 6 cases); recipe `recipes/slot_protection_kg_chain.json` (`effects_strict: true`, code-derived counts, verbatim verdicts/hits/misses/evictions/shared-prefix shares). `absence_claimable: false` strictly on every verdict, slot stat, eviction receipt, batch record, and KG triple. **Declared limitations**: unkeyed SHA-256 seals (`slrq:`/`slev:`), recorded claims are provenance not attestation (`records_are_claims_not_attestation: true`), offline/fixture scope only; de-scoped (unwired) surfaces: `live_model_gateway`, `live_kv_cache_allocator`, `live_streaming_scheduler`.
