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
