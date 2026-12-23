# `recipe/re-security` — Branch Harness Router (`AGENTS.md`)

Lean branch harness built from [re_security_kg_chain.json](recipes/re_security_kg_chain.json) (`6` steps, `4` harnesses). Composition snaps isolated harnesses together **through typed JSON artifact pipes**, never by merging prompts or Python environments.

## Branch Scope & Pinned Core

- **Owned harnesses (recipe-specific):**
  - `harness-reverse-engineering`
  - `harness-security-forensics`
- **Pinned shared core (never forked here):**
  - `harness-knowledge-graph`
  - `harness-ontology-spider`
  - Pinned to `spawned-harnesses` @ `05c03c34a54e1a4534c33b55718768779a59e054` (see [pinned_core.json](pinned_core.json) and [README.md](README.md)).
- **Flow-back rule:** Fix shared-core or `_compose/` issues on `spawned-harnesses` first, then cherry-pick or re-pin here. Promote verified generic fixes in `harness-reverse-engineering` / `harness-security-forensics` back to `spawned-harnesses`.

## Quick Workflow

1. **Validate & Run the Branch Recipe:**
   - `python _compose/compose_cli.py validate-recipe recipes/re_security_kg_chain.json`
   - `python _compose/compose_cli.py run recipes/re_security_kg_chain.json --run-dir .compose_runs/re_sec -o .compose_runs/re_sec/receipt.json --detail summary`
2. **Verify Provenance & Slice Parity:**
   - `python _compose/compose_cli.py inspect-receipt .compose_runs/re_sec/receipt.json`
   - `python _compose/compose_cli.py build-cards --verify` (`4/4` mirrors under [cards/](cards/_index.md))
   - `python _compose/compose_cli.py audit-recipes`
3. **Scoped Tests & Lint:**
   - `python -m pytest tests/` for branch-scoped root tests (includes kept Chunk 6 §A security negatives in `tests/test_security_chunk6_spawned.py`, CDC-lite root-watch tests in `tests/test_root_watch_cdc.py`, and dead-end DAG negatives in `tests/test_dag_dead_end_gate.py`).
   - Never run bare `pytest` from repo root (`harness-*/tests/` share basenames like `test_skills_smoke.py`); run each harness suite separately (`harness-reverse-engineering/tests/`, `harness-security-forensics/tests/`, `harness-knowledge-graph/tests/`, `harness-ontology-spider/tests/`).
   - Lint: `python -m ruff check _compose/ tests/`.

## Supported Interchange Ports (This Slice)

- `envelope/1`, `sarif/2.1.0`, `kg_triples/1`.

## Adjacent Surfaces

- `_compose/`: kept (runtime engine + CDC-lite root watch).
- `cards/`: trimmed to `4` mirrors + rebuilt `_index.md` / `landscape_graph.*`; `snap_memory.json` trimmed to `2` slice episodes.
- `scripts/` & `.ci/`: kept (`check_fixture_disclosure.py`, `compose_mypy_ratchet.py`, `mypy_compose_baseline.json`).
- `.github/workflows/ci.yml`: de-scoped to manual branch verification (shared workflow triggers remain `[main, spawned-harnesses]`).

## Boundaries & Honesty Notes

- Generic labels only; investigation material never enters GitHub.
- `compb:<sha256>` receipts are **unkeyed SHA-256 checksums** (not keyed signatures).
- `dock.yaml` `boundaries.paths`/`operations` are an **advisory denylist only**.
- `harness-reverse-engineering` `yara` scanning runs the unavailable-only branch unless `yara-python` is installed.
- `connections.json` holds `6` slice-scoped entries (`root_count: 0`, portable); `cards/snap_memory.json` and `catalog.json` remain existence-only (`expected_sha256: null`).
- Recipe freshness `STALE` (`unbacked_self_declared_receipt`) is pre-existing and accepted honestly.

## Commit Discipline (Standing Rule, 2026-12-22)

- **One commit per brief item, push once at the end, subject names the item.** Executor commits per item so verification runs commit-by-commit and a bad item reverts cleanly on its own. Single-item briefs are unchanged.
