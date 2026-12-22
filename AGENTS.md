# `recipe/conversation-reflection` — Branch-Scoped Router (`AGENTS.md`)

Lean **9-harness** conversation-reflection branch built from [conversation_reflection_ontology_loop.json](recipes/conversation_reflection_ontology_loop.json) (`17` steps, `9` harnesses).

## Branch Scope & Pinned Core

- **Owned harnesses (7):** `harness-mind-artifact-miner`, `harness-portal-hub`, `harness-data-lakehouse`, `harness-repo-distiller`, `harness-memory-graph`, `harness-self-evolution`, `harness-data-viz`.
- **Pinned shared core (2, never forked here):** `harness-knowledge-graph`, `harness-ontology-spider` pinned to `spawned-harnesses` @ `6fb1bf8ba63d666bddd8c67daf982b264feeb8e8` (see [pinned_core.json](pinned_core.json) and [README.md](README.md)).
- **Flow-back rule:** Fix shared-core or `_compose/` issues on `spawned-harnesses` first, then cherry-pick or re-pin here. Promote verified generic fixes in the 7 owned harnesses back to `spawned-harnesses`.

## Quick Workflow

1. **Validate & Run the Branch Recipe:**
   - `python _compose/compose_cli.py validate-recipe recipes/conversation_reflection_ontology_loop.json`
   - `python _compose/compose_cli.py run recipes/conversation_reflection_ontology_loop.json --run-dir .compose_runs/reflect -o .compose_runs/reflect/receipt.json --detail summary`
2. **Verify Provenance & Parity:**
   - `python _compose/compose_cli.py inspect-receipt .compose_runs/reflect/receipt.json`
   - `python _compose/compose_cli.py microkernel-check`
   - `python _compose/compose_cli.py build-cards --verify` (`9/9` mirrors under [cards/](cards/_index.md))
   - `python _compose/compose_cli.py audit-recipes --fail-on-broken`
3. **Scoped Tests & Lint:**
   - `python -m pytest tests/` (keeps `test_capability_and_cli_parity.py`, `test_declared_root_mission.py`, `test_principle_hygiene.py`, `test_root_watch_cdc.py`, `test_runtime_settings.py`, `test_security_chunk6_spawned.py`, and `test_branch_conversation_reflection.py`).
   - Run each harness suite separately (never bare `pytest` from repo root).
   - Lint: `python -m ruff check _compose/ tests/`.

## Adjacent Surfaces

- `_compose/`: kept (load-bearing: `compose_cli.py`, DAG runner, receipt verifier, fail-closed `root_watch.py`).
- `cards/`: trimmed to `9` mirrors + rebuilt `_index.md` / `landscape_graph.*`; `cards/benchmarks/` (`35` fleet scenarios + reports) deleted. Generated `_index.md` header, `212`-capability taxonomy / fleet-named subject in `landscape_graph.*`, and `catalog.json` `out_of_scope` strings referencing dropped harnesses are de-scoped in writing rather than forking `_compose/` or churning `CARD.md`. `snap_memory.json` trimmed to `7` slice-only episodes.
- `benchmarks/`: not present at repo root on `spawned-harnesses @ 6fb1bf8b`; `cards/benchmarks/` deleted.
- `scripts/` & `.ci/`: kept (`check_fixture_disclosure.py`, `compose_mypy_ratchet.py`, `mypy_compose_baseline.json`).
- `.github/workflows/ci.yml`: removed deleted `test_gate_negatives.py`, `yara-optional`, and unbuilt `verify-fts-parity`; push/PR triggers remain `[main, spawned-harnesses]`.

## Boundaries & Honesty Notes

- Generic labels only; investigation material never enters GitHub.
- `compb:<sha256>` receipts are **unkeyed SHA-256 checksums** (not keyed signatures).
- `dock.yaml` `boundaries.paths`/`operations` are an **advisory denylist only**.
- Portal-Hub connector families: only local files (incl. synced local cloud-drive paths) and SQLite are live read-only; external DB, S3/GCS, REST, GraphQL, and MCP are **audit/spec-only**.
- `connections.json` holds `14` slice-scoped entries (`root_count: 0`, portable); `conn:mind-artifact-miner-conversations-sample` is tree-hash verified via `_dir_tree_sha256`; `cards/snap_memory.json` and `catalog.json` remain existence-only (`expected_sha256: null`).
- Recipe freshness `STALE` (`unbacked_self_declared_receipt`) is pre-existing and accepted honestly.

## Commit Discipline (Standing Rule, 2026-12-22)

- **One commit per brief item, push once at the end, subject names the item.** Executor commits per item so verification runs commit-by-commit and a bad item reverts cleanly on its own. Single-item briefs are unchanged.
