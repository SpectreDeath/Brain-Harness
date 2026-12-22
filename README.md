# `recipe/osint-stylometry` — Branch Harness

Lean branch harness built from [`recipes/osint_stylometry_kg_chain.json`](recipes/osint_stylometry_kg_chain.json) (6 steps, 4 harnesses). Opening this branch loads only its 4-harness slice of the fleet rather than all 28 harnesses.

## Branch Scope

- **Recipe:** [`recipes/osint_stylometry_kg_chain.json`](recipes/osint_stylometry_kg_chain.json) (`osint_stylometry_kg_chain`)
- **Recipe-specific harnesses (owned here):**
  - `harness-osint`
  - `harness-stylometry-forensics`
- **Pinned shared core (never forked here):**
  - `harness-knowledge-graph`
  - `harness-ontology-spider`
- **Pinned shared core commit:** `spawned-harnesses` @ `8d1b26588753999a7e3f68d7412735717f2ab9e9` (machine-readable record in [`pinned_core.json`](pinned_core.json))
- **Composition runtime & registry:** `_compose/`, trimmed `connections.json` (5 bound entries), rebuilt `catalog.json`, `cards/` (4 mirrors + rebuilt landscape artifacts).

## Quick Verification

```powershell
python _compose/compose_cli.py build-cards --verify
python _compose/compose_cli.py validate-recipe recipes/osint_stylometry_kg_chain.json
python _compose/compose_cli.py run recipes/osint_stylometry_kg_chain.json --run-dir .compose_runs/osint_stylo -o .compose_runs/osint_stylo/receipt.json --detail summary
python _compose/compose_cli.py inspect-receipt .compose_runs/osint_stylo/receipt.json
```

## How Fixes Flow Back to `spawned-harnesses`

1. **Shared core (`harness-knowledge-graph`, `harness-ontology-spider`, `_compose/`):** Do **not** fork or edit independently on this branch. Land fixes on `spawned-harnesses` first, then cherry-pick or fast-forward/re-pin here and update `pinned_core_commit` in [`pinned_core.json`](pinned_core.json) and this README.
2. **Recipe-specific (`harness-osint`, `harness-stylometry-forensics`):** Iterate on this branch with generic fixtures only; promote verified generic improvements back to `spawned-harnesses` via cherry-pick or PR when ready for fleet-wide use.

## Data Hygiene

- Generic labels only in committed fixtures, tests, docs, and commit messages.
- Investigation material never enters GitHub or any recipe branch; bind external case roots in place locally without copying evidence into the repository.
