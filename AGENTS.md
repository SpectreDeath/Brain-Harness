# `recipe/osint-stylometry` — Branch Harness Router (`AGENTS.md`)

Lean branch harness built from [osint_stylometry_kg_chain.json](recipes/osint_stylometry_kg_chain.json) (`6` steps, `4` harnesses). Composition snaps isolated harnesses together **through typed JSON artifact pipes**, never by merging prompts or Python environments.

## Branch Scope & Pinned Core

- **Recipe-specific harnesses (owned on this branch):**
  - `harness-osint`
  - `harness-stylometry-forensics`
- **Pinned shared core (never forked here):**
  - `harness-knowledge-graph`
  - `harness-ontology-spider`
  - Pinned to `spawned-harnesses` @ `8d1b26588753999a7e3f68d7412735717f2ab9e9` (see [pinned_core.json](pinned_core.json) and [README.md](README.md)).
- **Shared-core flow-back:** Fix shared-core or `_compose/` issues on `spawned-harnesses` first, then cherry-pick or re-pin here. Promote verified generic improvements from `harness-osint` / `harness-stylometry-forensics` back to `spawned-harnesses`.

## Quick Workflow

1. **Validate & Run the Branch Recipe:**
   - `python _compose/compose_cli.py validate-recipe recipes/osint_stylometry_kg_chain.json`
   - `python _compose/compose_cli.py run recipes/osint_stylometry_kg_chain.json --run-dir .compose_runs/osint_stylo -o .compose_runs/osint_stylo/receipt.json --detail summary`
2. **Verify Provenance & Slice Parity:**
   - `python _compose/compose_cli.py inspect-receipt .compose_runs/osint_stylo/receipt.json`
   - `python _compose/compose_cli.py build-cards --verify` (`4/4` mirrors under [cards/](cards/_index.md))
   - `python _compose/compose_cli.py audit-recipes`
3. **Scoped Tests & Lint:**
   - Run `python -m pytest tests/` for branch-scoped root tests (never bare `pytest` from repo root — `harness-*/tests/` share basenames like `test_skills_smoke.py`).
   - Scope harness tests individually: `harness-osint/tests/`, `harness-stylometry-forensics/tests/`, `harness-knowledge-graph/tests/`, `harness-ontology-spider/tests/`.
   - Lint: `python -m ruff check _compose/ tests/`.

## Supported Interchange Ports (This Slice)

- `bundle/2`, `pipeline_report/1`, `envelope/1`, `kg_triples/1`.

## Boundaries & Honesty Notes

- Generic labels only in committed fixtures, tests, docs, and commit messages; investigation material never enters GitHub.
- `compb:<sha256>` composition receipts are **unkeyed SHA-256 checksums** (tamper-evident against accidental edits, not keyed cryptographic signatures).
- `dock.yaml` `boundaries.paths`/`operations` are an **advisory denylist only** (not a hard security sandbox).
- `connections.json` holds `5` slice-scoped entries (`root_count: 0`, portable); `cards/snap_memory.json` and `catalog.json` remain existence-only (`expected_sha256: null`).
- `cards/snap_memory.json` is trimmed to episodes whose `harness_chain` stays inside the 4 harnesses on this branch.
- `ontology-spider` interop tests are manual-only outside `requirements-ci.lock`.
