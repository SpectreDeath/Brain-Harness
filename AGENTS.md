# `recipe/code-arch` — Branch-Scoped Router (`AGENTS.md`)

Lean **5-harness** code, architecture, and docs branch built from [code_arch_kpd_docs_chain.json](recipes/code_arch_kpd_docs_chain.json) (`6` steps, `5` harnesses).

## Branch Scope & Pinned Core

- **Owned harnesses (3):** `harness-arch-modernizer`, `harness-kernel-plugin-dev`, `harness-docs-architect`.
  - **Shared-ownership guard:** `harness-arch-modernizer` and `harness-docs-architect` are also owned by `recipe/fleet-self-audit` (closed at `e42470f5`). Do **not** diverge either harness on this branch; any fix they need flows back to `spawned-harnesses` first.
- **Pinned shared core (2, never forked here — both called by recipe):** `harness-knowledge-graph`, `harness-ontology-spider` pinned to `spawned-harnesses` @ `6fb1bf8ba63d666bddd8c67daf982b264feeb8e8` (see [pinned_core.json](pinned_core.json) and [README.md](README.md)).
- **Flow-back rule:** Fix shared-core (`harness-knowledge-graph`, `harness-ontology-spider`, `_compose/`) and shared-owned (`harness-arch-modernizer`, `harness-docs-architect`) issues on `spawned-harnesses` first, then cherry-pick or re-pin here. Promote verified generic fixes in `harness-kernel-plugin-dev` back to `spawned-harnesses`.

## Quick Workflow

1. **Validate & Run the Branch Recipe:**
   - `python _compose/compose_cli.py validate-recipe recipes/code_arch_kpd_docs_chain.json`
   - `python _compose/compose_cli.py run recipes/code_arch_kpd_docs_chain.json --run-dir .compose_runs/code-arch -o .compose_runs/code-arch/receipt.json --detail summary`
2. **Verify Receipt & Cards:**
   - `python _compose/compose_cli.py inspect-receipt .compose_runs/code-arch/receipt.json`
   - `python _compose/compose_cli.py microkernel-check`
   - `python _compose/compose_cli.py build-cards --verify`
3. **Run Scoped Suites & Lint:**
   - Never run bare `pytest` from repo root (shared `test_skills_smoke.py` basenames collide across `harness-*/tests/`).
   - Root suite: `python -m pytest tests/ -v`
   - Included harness suites: run `python -m pytest harness-<name>/tests/` once per each of the `5` harnesses.
   - Lint: `python -m ruff check _compose/ tests/`

## Adjacent Surfaces Disposition

- `_compose/`: kept (load-bearing DAG runner, receipt verifier, card parity, CDC-lite `root_watch.py`).
- `cards/`: `23` non-slice mirrors + `cards/benchmarks/` deleted; `5` mirrors + rebuilt `_index.md` and `landscape_graph.*` retained. Generated fleet-shaped taxonomy/header strings (from pinned `_compose/`) and `catalog.json` `out_of_scope` notes referencing dropped harnesses are explicitly de-scoped. `snap_memory.json` trimmed to `2` slice-only episodes.
- `benchmarks/`: not present at repo root on `spawned-harnesses @ 6fb1bf8b`; `cards/benchmarks/` deleted.
- `scripts/` & `.ci/`: kept (`check_fixture_disclosure.py`, `compose_mypy_ratchet.py`, `mypy_compose_baseline.json`).
- `.github/workflows/ci.yml`: removed deleted `test_gate_negatives.py`, `portal_cli.py health`, `yara-optional`, and unbuilt `verify-fts-parity`; push/PR triggers remain `[main, spawned-harnesses]`.

## Boundaries & Honesty Notes

- Generic labels only; investigation material never enters GitHub.
- `compb:<sha256>` receipts are **unkeyed SHA-256 checksums** (not keyed signatures).
- `dock.yaml` `boundaries.paths`/`operations` are an **advisory denylist only**.
- `connections.json` holds `4` slice-scoped entries (`root_count: 0`, portable): `conn:arch-modernizer-arch-manifest-json`, `conn:kernel-plugin-dev-kpd-manifest-json`, `conn:docs-architect-doc-manifest-json`, `conn:ontology-spider-acme-mvo-ontology-json`.
- Recipe freshness `STALE` (`unbacked_self_declared_receipt`) is pre-existing and accepted honestly.

## Commit Discipline (Standing Rule, 2026-12-22)

- **One commit per brief item, push once at the end, subject names the item.** Executor commits per item so verification runs commit-by-commit and a bad item reverts cleanly on its own. Single-item briefs are unchanged.
