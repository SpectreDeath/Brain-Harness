# `recipe/code-arch` — Branch-Scoped Code, Architecture & Docs Harness

Lean **5-harness** branch built from [`recipes/code_arch_kpd_docs_chain.json`](recipes/code_arch_kpd_docs_chain.json) (`6` steps).

## Branch Scope

- **Recipe:** [`recipes/code_arch_kpd_docs_chain.json`](recipes/code_arch_kpd_docs_chain.json) — Architecture DAG & monolith scan + kernel plugin seam/type audit + developer docs symbol parity → Knowledge Graph fusion → Ontology Spider closure.
- **Owned harnesses (3):** `harness-arch-modernizer`, `harness-kernel-plugin-dev`, `harness-docs-architect`.
  - **Shared-ownership guard:** `harness-arch-modernizer` and `harness-docs-architect` are also owned by `recipe/fleet-self-audit` (closed at `e42470f5`). Do **not** diverge either harness on this branch; any fix they need flows back to `spawned-harnesses` first.
- **Pinned shared core (2, never forked here — both called by recipe):** `harness-knowledge-graph`, `harness-ontology-spider`.
- **Pinned shared core commit:** `spawned-harnesses` @ `6fb1bf8ba63d666bddd8c67daf982b264feeb8e8` (includes declared-roots fix2 `5028b506`, root-watch/filter fixes `dd2a9f86..6fb1bf8b`, and the commit-per-item `AGENTS.md` rule `6b1cc397`; machine-readable record in [`pinned_core.json`](pinned_core.json)).

## Adjacent Surfaces Disposition

| Surface | Disposition | Reason |
|---|---|---|
| `_compose/` | Kept (load-bearing) | `compose_cli.py`, DAG runner, receipt verifier, card parity, and fail-closed CDC-lite `root_watch.py` run this recipe and root checks. |
| `cards/` | Trimmed & rebuilt | `23` non-slice mirrors and `cards/benchmarks/` (`35` fleet scenarios + reports) deleted; `5` slice mirrors + rebuilt `_index.md` and `landscape_graph.*` retained. Generated `_index.md` header, `212`-capability taxonomy / fleet-named subject in `landscape_graph.*` (emitted by pinned `_compose/`), and `catalog.json` `out_of_scope` strings referencing dropped harnesses are explicitly de-scoped rather than forking `_compose/` or churning `CARD.md`. `snap_memory.json` trimmed `32` → `2` slice-only episodes. |
| `connections.json` | Trimmed | `34` → `4` slice-scoped entries (`root_count: 0`, portable): `conn:arch-modernizer-arch-manifest-json`, `conn:kernel-plugin-dev-kpd-manifest-json`, `conn:docs-architect-doc-manifest-json`, `conn:ontology-spider-acme-mvo-ontology-json`. |
| `benchmarks/` | Not present | Absent at repo root on `spawned-harnesses @ 6fb1bf8b`; `cards/benchmarks/` removed above. |
| `scripts/` & `.ci/` | Kept | Holds `check_fixture_disclosure.py`, `compose_mypy_ratchet.py`, and `mypy_compose_baseline.json`. |
| `.github/workflows/ci.yml` | Scoped + manual CI | Removed deleted `tests/test_gate_negatives.py`, `portal_cli.py health`, `yara-optional` (`harness-reverse-engineering`), and unbuilt `verify-fts-parity`; shared push/PR triggers remain `[main, spawned-harnesses]`, so branch verification is manual below. |

## Quick Verification (Manual CI)

```powershell
python _compose/compose_cli.py microkernel-check
python _compose/compose_cli.py build-cards --verify
python _compose/compose_cli.py validate-recipe recipes/code_arch_kpd_docs_chain.json
python _compose/compose_cli.py run recipes/code_arch_kpd_docs_chain.json --run-dir .compose_runs/code-arch -o .compose_runs/code-arch/receipt.json --detail summary
python _compose/compose_cli.py inspect-receipt .compose_runs/code-arch/receipt.json
python -m pytest tests/ -v
python -m ruff check _compose/ tests/
```

## How Fixes Flow Back to `spawned-harnesses`

1. **Shared core (`harness-knowledge-graph`, `harness-ontology-spider`, `_compose/`):** Never fork here. Land fixes on `spawned-harnesses` first, then cherry-pick or re-pin here and update `pinned_core_commit` in [`pinned_core.json`](pinned_core.json), `README.md`, and `AGENTS.md`.
2. **Shared-owned harnesses (`harness-arch-modernizer`, `harness-docs-architect`):** Also owned by `recipe/fleet-self-audit` (closed at `e42470f5`). Do **not** diverge them on this branch; land fixes on `spawned-harnesses` first, then cherry-pick or re-pin across both branches.
3. **Sole-owned harness (`harness-kernel-plugin-dev`):** Iterate here with generic fixtures only; promote verified generic improvements back to `spawned-harnesses`.

## Data Hygiene & Operational Notes

- Generic labels only; investigation material never enters GitHub.
- `compb:<sha256>` receipts are **unkeyed SHA-256 checksums** (not keyed signatures).
- Recipe freshness `STALE` (`unbacked_self_declared_receipt`) is pre-existing and accepted honestly.
