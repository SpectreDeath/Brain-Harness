# `recipe/agent-governance` — Branch-Scoped Agent Governance Harness

Lean **6-harness** branch built from [`recipes/agent_governance_eval_loop.json`](recipes/agent_governance_eval_loop.json) (`6` steps).

## Branch Scope

- **Recipe:** [`recipes/agent_governance_eval_loop.json`](recipes/agent_governance_eval_loop.json) — Reliability calibration + runtime permission guard + context budgeter + Pareto self-evolution + swarm consensus → fused Knowledge Graph.
- **Owned harnesses (5):** `harness-agent-reliability`, `harness-runtime-governor`, `harness-context-economizer` (includes `filter-output`), `harness-self-evolution` (shared with `recipe/conversation-reflection` — do not diverge here), `harness-swarm-orchestrator`.
- **Pinned shared core (1, never forked here):** `harness-knowledge-graph` only.
  - `harness-ontology-spider` is **dropped** on this branch (no step in `agent_governance_eval_loop` calls it).
- **Pinned shared core commit:** `spawned-harnesses` @ `6fb1bf8ba63d666bddd8c67daf982b264feeb8e8` (includes declared-roots fix2 `5028b506`, root-watch/filter fixes `dd2a9f86..6fb1bf8b`, and the commit-per-item `AGENTS.md` rule `6b1cc397`; machine-readable record in [`pinned_core.json`](pinned_core.json)).

## Adjacent Surfaces Disposition

| Surface | Disposition | Reason |
|---|---|---|
| `_compose/` | Kept (load-bearing) | `compose_cli.py`, DAG runner, receipt verifier, card parity, and fail-closed CDC-lite `root_watch.py` run this recipe and root checks. |
| `cards/` | Trimmed & rebuilt | `22` non-slice mirrors and `cards/benchmarks/` (`35` fleet scenarios + reports) deleted; `6` slice mirrors + rebuilt `_index.md` and `landscape_graph.*` retained. Generated `_index.md` header, `212`-capability taxonomy / fleet-named subject in `landscape_graph.*` (emitted by pinned `_compose/`), and `catalog.json` `out_of_scope` strings referencing dropped harnesses are explicitly de-scoped rather than forking `_compose/` or churning `CARD.md`. `snap_memory.json` trimmed `32` → `1` slice-only episode. |
| `connections.json` | Trimmed | `34` → `5` slice-scoped entries (`root_count: 0`, portable), keeping all 5 recipe `conn:*` IDs. |
| `benchmarks/` | Not present | Absent at repo root on `spawned-harnesses @ 6fb1bf8b`; `cards/benchmarks/` removed above. |
| `scripts/` & `.ci/` | Kept | Holds `check_fixture_disclosure.py`, `compose_mypy_ratchet.py`, and `mypy_compose_baseline.json`. |
| `.github/workflows/ci.yml` | Scoped + manual CI | Removed deleted `tests/test_gate_negatives.py`, `portal_cli.py health`, `yara-optional` (`harness-reverse-engineering`), and unbuilt `verify-fts-parity`; shared push/PR triggers remain `[main, spawned-harnesses]`, so branch verification is manual below. |

## Quick Verification (Manual CI)

```powershell
python _compose/compose_cli.py microkernel-check
python _compose/compose_cli.py build-cards --verify
python _compose/compose_cli.py validate-recipe recipes/agent_governance_eval_loop.json
python _compose/compose_cli.py run recipes/agent_governance_eval_loop.json --run-dir .compose_runs/gov -o .compose_runs/gov/receipt.json --detail summary
python _compose/compose_cli.py inspect-receipt .compose_runs/gov/receipt.json
python -m pytest tests/ -v
python -m ruff check _compose/ tests/
```

## How Fixes Flow Back to `spawned-harnesses`

1. **Shared core (`harness-knowledge-graph`, `_compose/`):** Never fork here. Land fixes on `spawned-harnesses` first, then cherry-pick or re-pin here and update `pinned_core_commit` in [`pinned_core.json`](pinned_core.json), `README.md`, and `AGENTS.md`.
2. **Cross-branch owned (`harness-self-evolution`):** Shared with `recipe/conversation-reflection`; do not diverge here — fix on `spawned-harnesses` first, then propagate.
3. **Branch-owned harnesses:** Iterate here with generic fixtures only; promote verified generic improvements back to `spawned-harnesses`.

## Data Hygiene & Operational Notes

- Generic labels only; investigation material never enters GitHub.
- `compb:<sha256>` receipts are **unkeyed SHA-256 checksums** (not keyed signatures).
- Recipe freshness `STALE` (`unbacked_self_declared_receipt`) is pre-existing and accepted honestly.
- Pre-existing core note (`spawned-harnesses @ 6fb1bf8b`): `_compose/recipe_registry.py` compares `ep_chain` (topological execution order) against `recipe_chain` (JSON declaration order), so multi-root DAGs can report `receipt_recipe_mismatch` after `refresh_recipes`; linear chains reach `FRESH` (covered by `test_refresh_then_audit_reaches_honest_fresh_e2e`). Fix belongs on `spawned-harnesses`, not forked here.
