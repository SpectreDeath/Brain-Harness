# `recipe/conversation-reflection` — Branch-Scoped Conversation Reflection Harness

Lean **9-harness** branch built from [`recipes/conversation_reflection_ontology_loop.json`](recipes/conversation_reflection_ontology_loop.json) (`17` steps).

## Branch Scope

- **Recipe:** [`recipes/conversation_reflection_ontology_loop.json`](recipes/conversation_reflection_ontology_loop.json) — Mind Artifact Miner (read-only conversations sample + timeline + Questio gate), Portal-Hub fetch, Data Lakehouse FK discovery, Repo Distiller trajectory/KI staging, Memory Graph Ebbinghaus/traps, Self-Evolution Compass R3, Data-Viz EDA → Knowledge Graph fusion → Ontology Spider (`.dialog`, SHACL-AF, PROV-O, bi-temporal).
- **Owned harnesses (7):** `harness-mind-artifact-miner`, `harness-portal-hub`, `harness-data-lakehouse`, `harness-repo-distiller`, `harness-memory-graph`, `harness-self-evolution`, `harness-data-viz`.
- **Pinned shared core (2, never forked here):** `harness-knowledge-graph`, `harness-ontology-spider`.
- **Pinned shared core commit:** `spawned-harnesses` @ `6fb1bf8ba63d666bddd8c67daf982b264feeb8e8` (includes declared-roots fix2 `5028b506`, root-watch/filter fixes `dd2a9f86..6fb1bf8b`, and the commit-per-item `AGENTS.md` rule `6b1cc397`; machine-readable record in [`pinned_core.json`](pinned_core.json)).

## Adjacent Surfaces Disposition

| Surface | Disposition | Reason |
|---|---|---|
| `_compose/` | Kept (load-bearing) | `compose_cli.py`, DAG runner, receipt verifier, card parity, and fail-closed CDC-lite `root_watch.py` run this recipe and root checks. |
| `cards/` | Trimmed & rebuilt | `19` non-slice mirrors and `cards/benchmarks/` (`35` fleet scenarios + reports) deleted; `9` slice mirrors + rebuilt `_index.md` and `landscape_graph.*` retained. Generated `_index.md` header, `212`-capability taxonomy / fleet-named subject in `landscape_graph.*` (emitted by pinned `_compose/`), and `catalog.json` `out_of_scope` strings referencing dropped harnesses are explicitly de-scoped rather than forking `_compose/` or churning `CARD.md`. `snap_memory.json` trimmed `32` → `7` slice-only episodes. |
| `connections.json` | Trimmed | `34` → `14` slice-scoped entries (`root_count: 0`, portable), keeping `conn:mind-artifact-miner-conversations-sample` (tree-hash verified directory binding). |
| `benchmarks/` | Not present | Absent at repo root on `spawned-harnesses @ 6fb1bf8b`; `cards/benchmarks/` removed above. |
| `scripts/` & `.ci/` | Kept | Holds `check_fixture_disclosure.py`, `compose_mypy_ratchet.py`, and `mypy_compose_baseline.json`. |
| `.github/workflows/ci.yml` | Scoped + manual CI | Removed deleted `tests/test_gate_negatives.py`, `yara-optional` (`harness-reverse-engineering`), and unbuilt `verify-fts-parity`; shared push/PR triggers remain `[main, spawned-harnesses]`, so branch verification is manual below. |

## Quick Verification (Manual CI)

```powershell
python _compose/compose_cli.py microkernel-check
python _compose/compose_cli.py build-cards --verify
python _compose/compose_cli.py validate-recipe recipes/conversation_reflection_ontology_loop.json
python _compose/compose_cli.py run recipes/conversation_reflection_ontology_loop.json --run-dir .compose_runs/reflect -o .compose_runs/reflect/receipt.json --detail summary
python _compose/compose_cli.py inspect-receipt .compose_runs/reflect/receipt.json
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
- Pre-existing core note (`spawned-harnesses @ 6fb1bf8b`): `_compose/recipe_registry.py` compares `ep_chain` (topological execution order) against `recipe_chain` (JSON declaration order), so multi-root DAGs can report `receipt_recipe_mismatch` after `refresh_recipes`; linear chains reach `FRESH` (covered by `test_refresh_then_audit_reaches_honest_fresh_e2e`). Fix belongs on `spawned-harnesses`, not forked here.
