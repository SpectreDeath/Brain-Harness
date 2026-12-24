# `recipe/re-security` — Branch Harness

Lean branch harness built from [`recipes/re_security_kg_chain.json`](recipes/re_security_kg_chain.json) (6 steps, 4 harnesses). Opening this branch loads only its 4-harness slice of the fleet rather than all 29 harnesses.

## Branch Scope

- **Recipe:** [`recipes/re_security_kg_chain.json`](recipes/re_security_kg_chain.json) (`re_security_kg_chain`) — passive ELF triage → SARIF 2.1.0 export → `security-forensics` ingest → `security-forensics` KG export (`sec_ingest_re → sec_kg → kg_fuse`) + `reverse-engineering` KG export (`re_kg → kg_fuse`) → `knowledge-graph` fusion.
- **Owned harnesses (recipe-specific):**
  - `harness-reverse-engineering`
  - `harness-security-forensics`
- **Pinned shared core (never forked here):**
  - `harness-knowledge-graph`
  - `harness-ontology-spider`
- **Pinned shared core commit:** `spawned-harnesses` @ `e757fb59f531fcc9f632da3ff5fc897ca483d89d` (machine-readable record in [`pinned_core.json`](pinned_core.json)).

## Adjacent Surfaces Disposition

| Surface | Disposition | Reason |
|---|---|---|
| `_compose/` | Kept | Required DAG validator, isolated runner, receipt verifier, card parity, and CDC-lite root watcher. |
| `cards/` | Trimmed & rebuilt | `25` non-slice mirrors deleted; `4` slice mirrors + rebuilt `_index.md` and `landscape_graph.*` retained; `snap_memory.json` trimmed from `32` → `2` episodes inside the 4-harness slice. |
| `connections.json` | Trimmed | `35` → `6` slice-scoped entries (`root_count: 0`, portable; external `mcp_gateway` dropped). |
| `scripts/` | Kept | Holds `check_fixture_disclosure.py` and `compose_mypy_ratchet.py` governance checks. |
| `.ci/` | Kept | Holds `mypy_compose_baseline.json` consumed by `scripts/compose_mypy_ratchet.py`. |
| `.github/workflows/ci.yml` | De-scoped (manual verification) | Workflow triggers stay `[main, spawned-harnesses]` to avoid forking shared CI YAML; run the verification commands below locally before pushing this branch. |

## Quick Verification (Manual CI)

```powershell
python _compose/compose_cli.py build-cards --verify
python _compose/compose_cli.py validate-recipe recipes/re_security_kg_chain.json
python _compose/compose_cli.py run recipes/re_security_kg_chain.json --run-dir .compose_runs/re_sec -o .compose_runs/re_sec/receipt.json --detail summary
python _compose/compose_cli.py inspect-receipt .compose_runs/re_sec/receipt.json
python -m pytest tests/ -v
python -m ruff check _compose/ tests/
```

## How Fixes Flow Back to `spawned-harnesses`

1. **Shared core (`harness-knowledge-graph`, `harness-ontology-spider`, `_compose/`):** Do **not** fork or edit independently here. Land fixes on `spawned-harnesses` first, then cherry-pick or re-pin here and update `pinned_core_commit` in [`pinned_core.json`](pinned_core.json), `README.md`, and `AGENTS.md`.
2. **Recipe-specific (`harness-reverse-engineering`, `harness-security-forensics`):** Iterate on this branch with generic fixtures only; promote verified generic improvements back to `spawned-harnesses` via cherry-pick or PR.

## Data Hygiene & Operational Notes

- Generic labels only in committed fixtures, tests, docs, and commit messages; investigation material never enters GitHub.
- `compb:<sha256>` receipts are **unkeyed SHA-256 checksums** (tamper-evident against accidental edits, not keyed cryptographic signatures).
- Recipe freshness `STALE` (`unbacked_self_declared_receipt`) is pre-existing and accepted honestly.
