# Architecture & Invariants: `harness-knowledge-graph`

Links: [README](../README.md) | [CLI Reference](CLI_REFERENCE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

## 1. Deep-Module Layered Topology

`harness-knowledge-graph` separates **ICM knowledge governance & Brain skills** from **pure-stdlib graph ingestion, ontology validation, Cypher/SQL verification, and fusion** through `_tools/kg_core/`:

1. **Skill CLI Adapter (`.agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py`)** — Thin `click` wrapper handling flags, UTF-8 Windows console streams (`configure_utf8_streams`), `@guarded` structured JSON error emission, and delivery byte-budgeting.
2. **Core Knowledge Graph Seam (`_tools/kg_core/`)** — Pure Python 3.11+ standard library modules with **zero `harness.*` imports** and **zero third-party runtime dependencies**:
   - **Layer 0 (Foundation):** `io_guard.py` (bounded JSON/CSV/text reads, path sanitization, secret/URI-auth redaction), `envelope.py` (`kg_core.envelope/1`, `ev:<sha256>`, 3-valued facets).
   - **Layer 1 (Interchange & Ontology):** `triple_ingest.py` (`osint_core.kg_triples/1`, `re_core.kg_triples/1`, `gis_core.kg_triples/1`, `sec_core.kg_triples/1`, CSV/JSONL), `ontology_gruber.py` (Gruber 5 criteria, cycle-safe `subClassOf` DAG + disjointness checks, TrustGraph small-schema bypass).
   - **Layer 2 (Query & Traversal Verification):** `cypher_etl.py` (static Cypher linter + parameterized idempotent `UNWIND`/`MERGE` plan generator), `sql_cte_verifier.py` (recursive CTE termination audit + bounded stdlib `sqlite3` `:memory:` execution).
   - **Layer 3 (Fusion & Bundles):** `graph_fusion.py` (cross-harness triple fusion, bi-temporal interval clamping & `as_of` filtering, deterministic connected communities), `kg_bundle.py` (`kg_core.bundle/2`, integrity verification, Mermaid/triples exports, ICM concept cards).
   - **Layer 4 (Orchestration):** `pipeline.py` (`run_kg_pipeline`).

## 2. Hard Epistemic & Safety Invariants

| Guardrail | Enforcement Mechanism |
|---|---|
| **Observed vs. Inferred Boundary** | Triples with `inferred: true` stay mapped to `DERIVED_HYPOTHESIS` and are never silently promoted to unflagged primary facts unless independently corroborated by observed evidence. |
| **Cycle-Safe Reasoning & Queries** | `subClassOf` hierarchies run DFS cycle detection; Cypher linter rejects unbounded `-[*]->` and mutating `MERGE`; SQL CTE verifier rejects missing depth bounds or path cycle guards. |
| **Tamper-Evident Provenance** | Every envelope carries deterministic `evidence_id` (`ev:<sha256>`) and every bundle carries `bundle_id` (`kgb:<sha256>`), verified on `inspect-bundle`. |
| **Offline-First & Secret Redaction** | Zero external DB network calls required; `neo4j://user:pass@` URIs, bearer tokens, and PEM keys redact automatically. |
