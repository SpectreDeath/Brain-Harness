# Architecture — `_compose`

`_compose/` provides a pure-stdlib composition catalog, task router, and isolated DAG recipe runner across all 22 `harness-*` workspaces without merging contexts, skills, or virtualenvs.

## Components

1. **`io_guard.py`**: `Budgets`, `ComposeFailure`, path traversal / `Brain Harness` boundary confinement (`assert_confined_path`), deterministic `canonical_json`, and `@guarded`.
2. **`ports.py`**: Typed interchange port validators (`kg_triples/1`, `bundle/2`, `envelope/1`, `sarif/2.1.0`, `geojson/1`, `pipeline_report/1`, `json/any`) and dot-path extractors.
3. **`port_contracts.json` + `catalog.py`**: Auto-discovers `README.md` mission/out-of-scope and `dock.yaml` tools, merges canonical CLI entrypoints + port contracts into deterministic `catalog.json`, and exposes `route_task`.
4. **`dag_runner.py` + `compose_cli.py`**: Validates acyclicity + port compatibility, executes each step in its own `cwd=harness_dir` subprocess, verifies every emitted artifact against its port schema, and emits a SHA-256 `compose_core.receipt/1` (`compb:<sha256>`).
