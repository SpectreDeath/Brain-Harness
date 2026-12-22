# `recipe/cloud-security` — Branch-Scoped Cloud & Security Audit Harness

Lean **3-harness** branch built from [`recipes/cloud_security_kg_chain.json`](recipes/cloud_security_kg_chain.json) (`5` steps).

## Branch Scope

- **Recipe:** [`recipes/cloud_security_kg_chain.json`](recipes/cloud_security_kg_chain.json) — Kubernetes manifest audit → SARIF 2.1.0 export → security-forensics ingest → security pipeline → Knowledge Graph fuse.
- **Owned harnesses (2):** `harness-cloud-k8s`, `harness-security-forensics`.
  - **Shared ownership note:** `harness-security-forensics` is also owned by `recipe/re-security`. Do **not** diverge it here; land any fix it needs on `spawned-harnesses` first and re-pin/cherry-pick across both branches.
- **Pinned shared core (1, never forked here):** `harness-knowledge-graph` only.
  - `harness-ontology-spider` is **dropped** on this branch by user decision (no step in `cloud_security_kg_chain` calls it).
- **Pinned shared core commit:** `spawned-harnesses` @ `6fb1bf8ba63d666bddd8c67daf982b264feeb8e8` (includes declared-roots fix2 `5028b506`, root-watch/filter fixes `dd2a9f86..6fb1bf8b`, and the commit-per-item `AGENTS.md` rule `6b1cc397`; machine-readable record in [`pinned_core.json`](pinned_core.json)).

## Adjacent Surfaces Disposition

| Surface | Disposition | Reason |
|---|---|---|
| `_compose/` | Kept (load-bearing) | `compose_cli.py`, DAG runner, receipt verifier, card parity, and fail-closed CDC-lite `root_watch.py` run this recipe and root checks. |
| `cards/` | Trimmed & rebuilt | `25` non-slice mirrors and `cards/benchmarks/` (`35` fleet scenarios + reports) deleted; `3` slice mirrors + rebuilt `_index.md` and `landscape_graph.*` retained. Generated `_index.md` header, `212`-capability taxonomy / fleet-named subject in `landscape_graph.*` (emitted by pinned `_compose/`), and `catalog.json` `out_of_scope` strings referencing dropped harnesses are explicitly de-scoped rather than forking `_compose/` or churning `CARD.md`. `snap_memory.json` trimmed `32` → `3` slice-only episodes. |
| `connections.json` | Trimmed | `34` → `2` slice-scoped entries (`root_count: 0`, portable): `conn:cloud-k8s-k8s-manifest-json`, `conn:security-forensics-sec-manifest-json`. |
| `benchmarks/` | Not present | Absent at repo root on `spawned-harnesses @ 6fb1bf8b`; `cards/benchmarks/` removed above. |
| `scripts/` & `.ci/` | Kept | Holds `check_fixture_disclosure.py`, `compose_mypy_ratchet.py`, and `mypy_compose_baseline.json`. |
| `.github/workflows/ci.yml` | Scoped + manual CI | Removed deleted `tests/test_gate_negatives.py`, `portal_cli.py health`, `yara-optional` (`harness-reverse-engineering`), and unbuilt `verify-fts-parity`; shared push/PR triggers remain `[main, spawned-harnesses]`, so branch verification is manual below. |

## Quick Verification (Manual CI)

```powershell
python _compose/compose_cli.py microkernel-check
python _compose/compose_cli.py build-cards --verify
python _compose/compose_cli.py validate-recipe recipes/cloud_security_kg_chain.json
python _compose/compose_cli.py run recipes/cloud_security_kg_chain.json --run-dir .compose_runs/cloud_sec -o .compose_runs/cloud_sec/receipt.json --detail summary
python _compose/compose_cli.py inspect-receipt .compose_runs/cloud_sec/receipt.json
python -m pytest tests/ -v
python -m ruff check _compose/ tests/
```

## How Fixes Flow Back to `spawned-harnesses`

1. **Shared core (`harness-knowledge-graph`, `_compose/`):** Never fork here. Land fixes on `spawned-harnesses` first, then cherry-pick or re-pin here and update `pinned_core_commit` in [`pinned_core.json`](pinned_core.json), `README.md`, and `AGENTS.md`.
2. **Cross-branch owned (`harness-security-forensics`):** Shared with `recipe/re-security`; do not diverge here — fix on `spawned-harnesses` first, then propagate.
3. **Branch-owned (`harness-cloud-k8s`):** Iterate here with generic fixtures only; promote verified generic improvements back to `spawned-harnesses`.

## Data Hygiene & Operational Notes

- Generic labels only; investigation material never enters GitHub.
- `compb:<sha256>` receipts are **unkeyed SHA-256 checksums** (not keyed signatures).
- Recipe freshness `STALE` (`unbacked_self_declared_receipt`) is pre-existing and accepted honestly.
- Pre-existing core note (`spawned-harnesses @ 6fb1bf8b`): `_compose/recipe_registry.py` compares `ep_chain` (topological execution order) against `recipe_chain` (JSON declaration order), so multi-root DAGs can report `receipt_recipe_mismatch` after `refresh_recipes`; linear chains reach `FRESH` (covered by `test_refresh_then_audit_reaches_honest_fresh_e2e`). Fix belongs on `spawned-harnesses`, not forked here.
