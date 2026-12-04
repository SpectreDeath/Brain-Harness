# Architecture & Invariants: `harness-ontology-spider`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-ontology-spider` separates **ICM system-map governance & ontology skills** from **pure-stdlib `.dialog` formal reasoning, Laya entropy scoring, SHACL-AF policy filtering, PROV-O traces, and bi-temporal memory normalization** through `_tools/ont_core/`:

1. **Skill CLI Adapter (`.agents/skills/ontology-spider/scripts/ont_cli.py`)** — Thin `click` wrapper handling flags, UTF-8 Windows streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and byte-budgeted delivery.
2. **Core Ontology Reasoning Seam (`_tools/ont_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**:
   - **Layer 0 (Foundation):** `io_guard.py` (bounded file reads, path sanitization, secret redaction), `envelope.py` (`ont_core.envelope/1`, `ev:<sha256>`, 3-valued facets).
   - **Layer 1 (Formal Reasoning & Entropy):** `dialog_reasoner.py` (`.dialog` + `kg_triples/1` loader, cycle-safe BFS transitive closure, shortest path, closed-world negation & cardinality checks), `laya_entropy.py` (Shannon attribute information gain + temperature-clamped softmax & normalized decision entropy).
   - **Layer 2 (Policy, Provenance & Bi-Temporal):** `shacl_prov.py` (SHACL-AF subject-IRI/predicate policy filter with bounded node cache & open/strict fallback + dual named-graph PROV-O traces `urn:graph:observed` vs. `urn:graph:inferred`), `memory_lifecycle.py` (bi-temporal `as_of` evaluation, future-tense `valid_at` clamping, contradiction invalidation, RRF & MMR reranking).
   - **Layer 3–4 (Bundles & Pipeline):** `ont_bundle.py` (`ont_core.bundle/2`, `ont_core.kg_triples/1` export for `harness-knowledge-graph`, ICM `system_map` markdown cards), `pipeline.py` (`run_ont_pipeline`).

## 2. Hard Epistemic & Safety Invariants

| Guardrail | Enforcement Mechanism |
|---|---|
| **Cycle-Safe Bounded Reasoning** | `run_dialog_queries` enforces explicit `max_depth` bounds and visited-set cycle blocking (`cycles_detected`). |
| **Dual Named-Graph Provenance** | `build_provo_named_graphs` partitions observed claims (`urn:graph:observed`) from derived inferences (`urn:graph:inferred`). |
| **Bi-Temporal Future-Tense Clamping** | `normalize_bitemporal_facts` clamps `valid_at > reference_time` and invalidates contradicted fact IDs deterministically. |
