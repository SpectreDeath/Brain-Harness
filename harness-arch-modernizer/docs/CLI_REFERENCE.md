# CLI Reference: `harness-arch-modernizer`

Links: [README](../README.md) | [Architecture](ARCHITECTURE.md) | [Worked Use Cases](USE_CASES.md) | [Operations Runbook](RUNBOOK.md)

Entrypoint script: `.agents/skills/architecture-deepening-workflow/scripts/arch_cli.py`

## Commands

| Command | Purpose |
|---|---|
| `scan-hotspots <TARGET>` | Scan Python modules for Rule 11 line-count, nesting, and shallow-module hotspots. |
| `map-dag <TARGET_DIR>` | Build causal module import DAG, detect cycles, and compute blast radii. |
| `plan-split <PY_FILE>` | Cluster internal symbols into cohesive split candidates guarded by `--test` characterization tests. |
| `inspect-bundle <BUNDLE>` / `kg-export <BUNDLE>` | Verify `arch_core.bundle/2` checksums and emit `arch_core.kg_triples/1`. |
| `codegraph-index <TARGET_DIR>` | Index Python symbols, imports, and call edges from a declared root using static AST and optional CDC-lite `--state-file`. |
| `codegraph-query <TARGET>` | Query `--callers`, `--imports`, or `--symbol` against a `spannercg` index envelope or declared root with coverage honesty. |
| `codegraph-pipeline <MANIFEST>` | Run bounded static AST `spannercg` indexing and queries from a manifest, emitting a KG-ready bundle. |
| `run-pipeline <MANIFEST>` | Run end-to-end hotspot scan, causal DAG, split planning, and bundling pipeline. |
