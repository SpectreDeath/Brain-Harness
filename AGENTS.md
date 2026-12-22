# `recipe/fleet-self-audit` — Branch-Scoped Audit Router (`AGENTS.md`)

Lean **branch-scoped audit** harness built from [fleet_self_audit_mission.json](recipes/fleet_self_audit_mission.json) (`9` steps, `7` harnesses).

> **Scope honesty:** This branch audits the **7-harness slice**, **not** the full 28-harness fleet. `catalog.json` (`7` harnesses) and `cards/snap_memory.json` (`5` episodes) are trimmed to this slice. A green run proves the **audit pipeline**, not fleet-wide health.

## Branch Scope & Pinned Core

- **Owned harnesses (5):** `harness-portal-hub`, `harness-data-viz`, `harness-repo-distiller`, `harness-arch-modernizer`, `harness-docs-architect`.
- **Pinned shared core (2, never forked here):** `harness-knowledge-graph`, `harness-ontology-spider` pinned to `spawned-harnesses` @ `6fb1bf8ba63d666bddd8c67daf982b264feeb8e8` (see [pinned_core.json](pinned_core.json) and [README.md](README.md)).
- **Flow-back rule:** Fix shared-core or `_compose/` issues on `spawned-harnesses` first, then cherry-pick or re-pin here. Promote verified generic fixes in the 5 owned harnesses back to `spawned-harnesses`.

## Quick Workflow

1. **Validate & Run the Branch Audit Recipe:**
   - `python _compose/compose_cli.py validate-recipe recipes/fleet_self_audit_mission.json`
   - `python _compose/compose_cli.py run recipes/fleet_self_audit_mission.json --run-dir .compose_runs/audit -o .compose_runs/audit/receipt.json --detail summary`
2. **Verify Provenance, Slice Parity & Root Freshness:**
   - `python _compose/compose_cli.py inspect-receipt .compose_runs/audit/receipt.json`
   - `python _compose/compose_cli.py build-cards --verify` (`7/7` mirrors under [cards/](cards/_index.md))
   - `python _compose/compose_cli.py audit-recipes`
   - `python _compose/compose_cli.py check-root-freshness <receipt.json>`
3. **Scoped Tests & Lint:**
   - `python -m pytest tests/` (keeps `test_root_watch_cdc.py`, `test_declared_root_mission.py`, `test_security_chunk6_spawned.py`, `test_capability_and_cli_parity.py`, `test_principle_hygiene.py`, `test_runtime_settings.py`, and `test_branch_fleet_self_audit.py`).
   - Run each harness suite separately (never bare `pytest` from repo root).
   - Lint: `python -m ruff check _compose/ tests/`.

## Adjacent Surfaces

- `_compose/`: kept (load-bearing: `compose_cli.py`, DAG runner, receipt verifier, fail-closed `root_watch.py`).
- `cards/`: trimmed to `7` mirrors + rebuilt `_index.md` / `landscape_graph.*`; `cards/benchmarks/` (`35` fleet scenarios + reports) deleted. Generated `_index.md` header, `212`-capability taxonomy / fleet-named subject in `landscape_graph.*`, dropped snap-target reference in `_index.md`, and `catalog.json` `out_of_scope` strings are de-scoped in writing rather than forking `_compose/` or churning `CARD.md`. `snap_memory.json` trimmed to `5` slice episodes (profiled by `viz_memory`; `ep:3d59b615536821ea` keeps its historical query label).
- `benchmarks/`: not present at repo root on `spawned-harnesses` base `6fb1bf8b`; `cards/benchmarks/` deleted.
- `scripts/` & `.ci/`: kept (`check_fixture_disclosure.py`, `compose_mypy_ratchet.py`, `mypy_compose_baseline.json`).
- `.github/workflows/ci.yml`: removed deleted `test_gate_negatives.py` and `yara-optional` references so manual dispatch matches this slice; push/PR triggers remain `[main, spawned-harnesses]`.

## Boundaries & Honesty Notes

- Generic labels only; investigation material never enters GitHub.
- `compb:<sha256>` receipts are **unkeyed SHA-256 checksums** (not keyed signatures).
- `dock.yaml` `boundaries.paths`/`operations` are an **advisory denylist only**.
- Portal-Hub connector families: only local files (incl. synced local cloud-drive paths) and SQLite are live read-only; external DB, S3/GCS, REST, GraphQL, and MCP are **audit/spec-only**.
- `connections.json` holds `11` slice-scoped entries (`root_count: 0`, portable); `cards/snap_memory.json` and `catalog.json` remain existence-only (`expected_sha256: null`).
- Recipe freshness `STALE` (`unbacked_self_declared_receipt`) is pre-existing and accepted honestly.
- Pre-existing core note (`spawned-harnesses @ 6fb1bf8b`): `_compose/recipe_registry.py` compares topological `ep_chain` vs declaration-order `recipe_chain`, so multi-root DAGs (`fleet_self_audit_mission.json`) report `receipt_recipe_mismatch` after `refresh_recipes`; fix belongs on `spawned-harnesses` first, not forked here.

## Commit Discipline (Standing Rule, 2026-12-22)

- **One commit per brief item, push once at the end, subject names the item.** Executor commits per item so verification runs commit-by-commit and a bad item reverts cleanly on its own. Single-item briefs are unchanged.
