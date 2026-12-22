# `recipe/agent-governance` — Branch-Scoped Router (`AGENTS.md`)

Lean **6-harness** agent-governance branch built from [agent_governance_eval_loop.json](recipes/agent_governance_eval_loop.json) (`6` steps, `6` harnesses).

## Branch Scope & Pinned Core

- **Owned harnesses (5):** `harness-agent-reliability`, `harness-runtime-governor`, `harness-context-economizer` (includes `filter-output`), `harness-self-evolution` (shared with `recipe/conversation-reflection` — do not diverge here), `harness-swarm-orchestrator`.
- **Pinned shared core (1, never forked here):** `harness-knowledge-graph` pinned to `spawned-harnesses` @ `6fb1bf8ba63d666bddd8c67daf982b264feeb8e8` (see [pinned_core.json](pinned_core.json) and [README.md](README.md)). `harness-ontology-spider` is dropped (no step in `agent_governance_eval_loop` calls it).
- **Flow-back rule:** Fix shared-core, `_compose/`, or `harness-self-evolution` issues on `spawned-harnesses` first, then cherry-pick or re-pin here. Promote verified generic fixes in the remaining owned harnesses back to `spawned-harnesses`.

## Quick Workflow

1. **Validate & Run the Branch Recipe:**
   - `python _compose/compose_cli.py validate-recipe recipes/agent_governance_eval_loop.json`
   - `python _compose/compose_cli.py run recipes/agent_governance_eval_loop.json --run-dir .compose_runs/gov -o .compose_runs/gov/receipt.json --detail summary`
2. **Verify Provenance & Parity:**
   - `python _compose/compose_cli.py inspect-receipt .compose_runs/gov/receipt.json`
   - `python _compose/compose_cli.py microkernel-check`
   - `python _compose/compose_cli.py build-cards --verify` (`6/6` mirrors under [cards/](cards/_index.md))
   - `python _compose/compose_cli.py audit-recipes --fail-on-broken`
3. **Scoped Tests & Lint:**
   - `python -m pytest tests/` (keeps `test_branch_agent_governance.py`, `test_capability_and_cli_parity.py`, `test_principle_hygiene.py`, `test_root_watch_cdc.py`, `test_runtime_settings.py`, and `test_security_chunk6_spawned.py`).
   - Run each harness suite separately (never bare `pytest` from repo root).
   - Lint: `python -m ruff check _compose/ tests/`.

## Adjacent Surfaces

- `_compose/`: kept (load-bearing: `compose_cli.py`, DAG runner, receipt verifier, fail-closed `root_watch.py`).
- `cards/`: trimmed to `6` mirrors + rebuilt `_index.md` / `landscape_graph.*`; `cards/benchmarks/` (`35` fleet scenarios + reports) deleted. Generated `_index.md` header, `212`-capability taxonomy / fleet-named subject in `landscape_graph.*`, and `catalog.json` `out_of_scope` strings referencing dropped harnesses are de-scoped in writing rather than forking `_compose/` or churning `CARD.md`. `snap_memory.json` trimmed to `1` slice-only episode.
- `benchmarks/`: not present at repo root on `spawned-harnesses @ 6fb1bf8b`; `cards/benchmarks/` deleted.
- `scripts/` & `.ci/`: kept (`check_fixture_disclosure.py`, `compose_mypy_ratchet.py`, `mypy_compose_baseline.json`).
- `.github/workflows/ci.yml`: removed deleted `test_gate_negatives.py`, `portal_cli.py health`, `yara-optional`, and unbuilt `verify-fts-parity`; push/PR triggers remain `[main, spawned-harnesses]`.

## Boundaries & Honesty Notes

- Generic labels only; investigation material never enters GitHub.
- `compb:<sha256>` receipts are **unkeyed SHA-256 checksums** (not keyed signatures).
- `dock.yaml` `boundaries.paths`/`operations` are an **advisory denylist only**.
- `connections.json` holds `5` slice-scoped entries (`root_count: 0`, portable), matching all 5 recipe `conn:*` IDs.
- Recipe freshness `STALE` (`unbacked_self_declared_receipt`) is pre-existing and accepted honestly.

## Commit Discipline (Standing Rule, 2026-12-22)

- **One commit per brief item, push once at the end, subject names the item.** Executor commits per item so verification runs commit-by-commit and a bad item reverts cleanly on its own. Single-item briefs are unchanged.
