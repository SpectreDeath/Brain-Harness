# CLI Reference: `harness-knowledge-graph`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/knowledge-graph-pipeline/scripts/kg_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `ingest-triples <SOURCE>` | Normalize `osint_core.kg_triples/1`, `re_core.kg_triples/1`, CSV, or JSONL triples into `kg_core.envelope/1`. |
| `validate-ontology <ONTOLOGY_JSON>` | Audit an ontology against Gruber's 5 criteria, `subClassOf` acyclicity, disjointness, and optional `--triples` coverage. |
| `lint-cypher <CYPHER_FILE>` | Run static checks for unbounded traversals (`CYP001`), volatile `MERGE` (`CYP002`), and string interpolation (`CYP003`). |
| `verify-sql-cte <SQL_FILE>` | Verify recursive CTE depth/cycle guards statically and optionally execute in `sqlite3 :memory:` with `--triples`. |
| `fuse <TRIPLE_FILES...>` | Fuse multiple triple sources with `--as-of` bi-temporal filtering, `--mermaid-out`, and `--cypher-out`. |
| `pack-bundle <ENVELOPES...>` | Seal verified `kg_core.envelope/1` artifacts into a `kg_core.bundle/2`. |
| `inspect-bundle <BUNDLE>` | Verify `bundle_id` and per-envelope `evidence_id` integrity. |
| `export-triples <FUSED_FILE>` | Export standardized `kg_core.kg_triples/1` JSON. |
| `run-pipeline <MANIFEST>` | Execute full end-to-end ingestion, validation, Cypher/SQL checks, fusion, and bundling. |
| `bitemporal <MANIFEST>` | Replay bi-temporal edge events (`valid_at`/`invalid_at`/`created_at`/`expired_at`), evaluate dual-axis `as_of_valid`/`as_of_known` queries, enforce gated invalidation & conflict coexistence, pack `kg_core.bundle/2`, and export backward-compatible `kg_core.kg_triples/1`. `absence_claimable` is always `false`. |
