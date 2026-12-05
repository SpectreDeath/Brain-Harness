# Architecture — `lake_core`

`_tools/lake_core` provides a pure-stdlib data lakehouse governance seam for `harness-data-lakehouse` with zero external database calls, zero third-party runtime dependencies, and zero `harness.*` imports.

## Layering

1. **Guards & Envelopes (`io_guard.py`, `envelope.py`)**: bounded reads (`Budgets`), structured `TargetFailure` exits via `@guarded`, 3-valued facets (`available`/`absent`/`unknown`), and `lake_core.envelope/1` hashing (`ev:<sha256>`).
2. **Domain Analyzers**:
   - `data_contract.py`: Open Data Contract schema, SLA, PII tag, and sample-row verification.
   - `medallion_profiler.py`: CSV/JSONL null/cardinality profiler, Bronze/Silver/Gold tier classifier, and deterministic golden-record deduplication.
   - `sql_dag_verifier.py`: static SQL table-lineage DAG extraction, Kahn topological ordering, cycle detection, and destructive DDL guard.
3. **Bundles & Pipeline (`lake_bundle.py`, `pipeline.py`)**: tamper-evident `lake_core.bundle/2` (`lakeb:<sha256>`) packing and `lake_core.kg_triples/1` export.
