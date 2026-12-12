# CLI Reference — `lake_cli.py`

Entrypoint: `.agents/skills/data-management-architect/scripts/lake_cli.py`

## Subcommands

- `run-pipeline <manifest> [--detail auto|summary|complete] [-o FILE]` — validate contract, profile CSV/JSONL Medallion dataset, verify SQL DAG, and pack `lake_core.bundle/2`.
- `validate-contract <contract_file> [--rows FILE]` — validate Open Data Contract fields and sample rows.
- `infer-schema <dataset_file> [--dataset NAME] [--owner NAME] [--layer LAYER]` — infer Open Data Contract logical types (`integer`, `float`, `boolean`, `timestamp`, `json`, `string`) and nullability from CSV/JSONL rows.
- `diff-contracts <old_contract> <new_contract>` — compare two Open Data Contracts and classify breaking vs non-breaking schema drift.
- `discover-fks [tables_json] [--table name=path]... [--min-containment 0.85]` — discover value-confirmed semantic foreign keys with dense-integer coincidence and join fanout guards.
- `merge-contract <existing_contract> <refreshed_contract>` — refresh physical column/type shape while preserving human-curated metadata (`description`, `owner`, `certified`, `intent`, `pii`).
- `profile-dataset <dataset_file> [--key-field entity_id]` — profile null rates and golden-record survivorship merge counts.
- `verify-dag <dag_file>` — verify declarative SQL query lineage and acyclicity without connecting to a warehouse.
- `inspect-bundle <bundle_file>` — verify `lake_core.bundle/2` and nested `ev:<sha256>` checksums.
- `kg-export <bundle_file>` — emit `lake_core.kg_triples/1` triples for downstream KG fusion.
