# `recipe/fleet-self-audit` — Branch-Scoped Audit Harness

Lean **branch-scoped audit** harness built from [`recipes/fleet_self_audit_mission.json`](recipes/fleet_self_audit_mission.json) (`9` steps, `7` harnesses).

> **Scope honesty:** This is a **branch-scoped audit** of the **7-harness slice**, **not** a full-fleet audit. Both `catalog.json` (`7` harnesses) and `cards/snap_memory.json` (trimmed to `5` episodes inside the slice) are slice-only; a green run here proves the **audit pipeline**, **not** health of the other 21 harnesses on `spawned-harnesses`.

## Branch Scope

- **Recipe:** [`recipes/fleet_self_audit_mission.json`](recipes/fleet_self_audit_mission.json) (`fleet_self_audit_mission`) — Portal-Hub catalog + trimmed snap-memory fetches → Data-Viz EDA on trimmed snap memory + distiller/arch/docs audits → Knowledge-Graph fuse/export → Ontology-Spider query.
- **Owned harnesses (5):** `harness-portal-hub`, `harness-data-viz`, `harness-repo-distiller`, `harness-arch-modernizer`, `harness-docs-architect`.
- **Pinned shared core (2, never forked here):** `harness-knowledge-graph`, `harness-ontology-spider`.
- **Pinned shared core commit:** `spawned-harnesses` @ `6fb1bf8ba63d666bddd8c67daf982b264feeb8e8` (includes declared-roots fix2 `5028b506`, root-watch/filter fixes `dd2a9f86..accddb57` and `0e233e2d..6fb1bf8b`, and the commit-per-item `AGENTS.md` rule `6b1cc397`; machine-readable record in [`pinned_core.json`](pinned_core.json)).

## Adjacent Surfaces Disposition

| Surface | Disposition | Reason |
|---|---|---|
| `_compose/` | Kept (load-bearing) | `compose_cli.py`, DAG runner, receipt verifier, card parity, and fail-closed CDC-lite `root_watch.py` are load-bearing on this audit branch. |
| `cards/` | Trimmed & rebuilt | `21` non-slice mirrors and `cards/benchmarks/` (`35` fleet scenarios + reports) deleted; `7` slice mirrors + rebuilt `_index.md` and `landscape_graph.*` retained. Generated `_index.md` header, `212`-capability taxonomy / fleet-named subject in `landscape_graph.*` (emitted by pinned `_compose/`), `harness-portal-hub` snap target entry, and `catalog.json` `out_of_scope` strings referencing dropped harnesses are explicitly de-scoped rather than forking `_compose/` or churning `CARD.md`. `snap_memory.json` trimmed `32` → `5` slice-only episodes (the profiled input to `viz_memory`; `ep:3d59b615536821ea` retains its historical `spawned-harnesses` query label). |
| `connections.json` | Trimmed | `34` → `11` slice-scoped entries (`root_count: 0`, portable), keeping `conn:catalog-json`, `conn:cards-snap-memory-json`, and all manifest connections used by the recipe. |
| `benchmarks/` | Not present | Absent at repo root on `spawned-harnesses` base `6fb1bf8b`; `cards/benchmarks/` removed above. |
| `scripts/` | Kept | Holds `check_fixture_disclosure.py` and `compose_mypy_ratchet.py` governance checks. |
| `.ci/` | Kept | Holds `mypy_compose_baseline.json` consumed by `scripts/compose_mypy_ratchet.py`. |
| `.github/workflows/ci.yml` | Scoped + manual CI | Removed deleted `tests/test_gate_negatives.py` and `yara-optional` (`harness-reverse-engineering`) references so manual `workflow_dispatch` matches this branch; shared push/PR triggers remain `[main, spawned-harnesses]` (matching `recipe/re-security`). |

## Quick Verification (Manual CI)

```powershell
python _compose/compose_cli.py build-cards --verify
python _compose/compose_cli.py validate-recipe recipes/fleet_self_audit_mission.json
python _compose/compose_cli.py run recipes/fleet_self_audit_mission.json --run-dir .compose_runs/audit -o .compose_runs/audit/receipt.json --detail summary
python _compose/compose_cli.py inspect-receipt .compose_runs/audit/receipt.json
python -m pytest tests/ -v
python -m ruff check _compose/ tests/
```

## How Fixes Flow Back to `spawned-harnesses`

1. **Shared core (`harness-knowledge-graph`, `harness-ontology-spider`, `_compose/`):** Never fork here. Land fixes on `spawned-harnesses` first, then cherry-pick or re-pin here and update `pinned_core_commit` in [`pinned_core.json`](pinned_core.json), `README.md`, and `AGENTS.md`.
2. **Owned slice harnesses:** Iterate here with generic fixtures only; promote verified generic improvements back to `spawned-harnesses`.

## Data Hygiene & Operational Notes

- Generic labels only; investigation material never enters GitHub.
- `compb:<sha256>` receipts are **unkeyed SHA-256 checksums** (not keyed signatures).
- Recipe freshness `STALE` (`unbacked_self_declared_receipt`) is pre-existing and accepted honestly.
- Pre-existing core note (`spawned-harnesses @ 6fb1bf8b`): `_compose/recipe_registry.py` compares `ep_chain` (topological execution order) against `recipe_chain` (JSON declaration order), so multi-root DAGs like `fleet_self_audit_mission.json` report `receipt_recipe_mismatch` after `refresh_recipes`; linear chains reach `FRESH` (covered by `test_refresh_then_audit_reaches_honest_fresh_e2e`). Fix belongs on `spawned-harnesses`, not forked here.
