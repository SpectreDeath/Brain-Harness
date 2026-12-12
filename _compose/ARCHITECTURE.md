# Architecture — `_compose`

`_compose/` provides a pure-stdlib composition catalog, task router, and isolated DAG recipe runner across all 26 `harness-*` workspaces (`57` typed snap connections and `13` multi-harness recipes) without merging contexts, skills, or virtualenvs.

## Components

1. **`io_guard.py`**: `Budgets`, `ComposeFailure`, path traversal / `Brain Harness` boundary confinement (`assert_confined_path`), deterministic `canonical_json`, and `@guarded`.
2. **`ports.py`**: Typed interchange port validators (`kg_triples/1`, `bundle/2`, `envelope/1`, `sarif/2.1.0`, `geojson/1`, `records/1`, `action_proposal/1`, `eval_report/1`, `pipeline_report/1`, `json/any`) and dot-path extractors.
3. **`port_contracts.json` + `catalog.py`**: Auto-discovers `README.md` mission/out-of-scope and `dock.yaml` tools, merges canonical CLI entrypoints + port contracts into deterministic `catalog.json`, and exposes `route_task`.
4. **`dag_runner.py` + `compose_cli.py`**: Validates acyclicity + port compatibility, executes each step in its own `cwd=harness_dir` subprocess, verifies every emitted artifact against its port schema, and emits a SHA-256 `compose_core.receipt/1` (`compb:<sha256>`).
5. **`microkernel.py` + `cards.py` + `landscape_kg.py`**: Validates each harness's `microkernel.json` (`ActionGateResult`, `HarnessExecutionGuidance`), builds synced `Rule-37` `CARD.md` + `cards/harness-*.md` mirrors, and compiles the root ontological graph (`cards/landscape_graph.json`, `cards/landscape.dialog`, `cards/landscape_graph.cypher`).
6. **`decision_engine.py` + `snap_memory.py` + `approval_store.py` + `benchmark.py` + `dashboard.py`**: Synthesizes multi-harness `Rule-55` snap DAGs with inhibitory boundaries, capability taxonomy, common-sink convergence bridging, and bi-temporal Ebbinghaus/RRF snap memory (`cards/snap_memory.json`), plus 34-scenario A/B/C/D ablation benchmarking, the `experiment` prompt microscope, persisted kinetic action approvals (`ApprovalStore`), and an offline-capable `ThreadingHTTPServer` 7-tab browser UI dashboard (`compose_cli.py dashboard`, featuring **Goal → Synthesize → Run** with inline **SVG DAG visualization**, **5-Check Ontology Triage**, and the **Human Approval Inbox**).
