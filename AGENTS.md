# Spawned Harnesses — Composition Router (`AGENTS.md`)

Spawning isolates context windows and dependencies inside each `harness-*` workspace. Composition snaps them back together **through typed JSON artifact pipes**, never by merging prompts or Python environments.

## Quick Routing & Snap-Together Workflow

1. **Discover / Route a Goal:**
   - `python _compose/compose_cli.py route "audit kubernetes rbac and ingest sarif into security forensics"`
   - Inspect all discovered harnesses and compatible edges in [catalog.json](catalog.json) or via `python _compose/compose_cli.py list-connections`.
2. **Validate & Run a Multi-Harness Recipe:**
   - `python _compose/compose_cli.py validate-recipe recipes/cloud_security_kg_chain.json`
   - `python _compose/compose_cli.py run recipes/cloud_security_kg_chain.json --run-dir .compose_runs/demo -o .compose_runs/demo/receipt.json --detail summary`
3. **Verify Execution Provenance:**
   - Every run writes step artifacts cleanly under an isolated run directory and emits a SHA-256 integrity `compb:<sha256>` receipt verified by `python _compose/compose_cli.py inspect-receipt .compose_runs/demo/receipt.json` (pass `--run-dir` if moved).
   - Pass `--record-memory` (and optional `--memory-file`) to `run` or `experiment --execute` to log verified execution episodes into [snap_memory.json](cards/snap_memory.json).
4. **Domain Microkernels, Landscape Cards & Interactive Decision Lab:**
   - Each of the `28` harnesses carries a `microkernel.json` and `Rule-37` `CARD.md` mirrored under [cards/](cards/_index.md) alongside [landscape_graph.json](cards/landscape_graph.json), [landscape.dialog](cards/landscape.dialog), and [snap_memory.json](cards/snap_memory.json).
   - Synthesize plans or test strategies interactively via `python _compose/compose_cli.py decide "<goal>" --emit-recipe`, `python _compose/compose_cli.py experiment "<goal>" --execute`, `python _compose/compose_cli.py benchmark-landscape`, or launch the 8-tab localhost UI (`python _compose/compose_cli.py dashboard`) with **Snap Studio & Triage** and the **Human Approval Inbox**.

## Supported Interchange Ports

- `pipeline_report/1`, `bundle/2` (`<tag>b:<sha256>` / `case:<sha256>`), `envelope/1` (`ev:<sha256>`), `kg_triples/1`, `sarif/2.1.0`, `geojson/1`, `records/1`, `action_proposal/1`, `eval_report/1`, `json/any`.

## Boundaries

- Never modify `dock.yaml` to break `DockManifest` loading, never import `harness.*` inside `_compose/` or `_tools/*_core/` (core seams permit Python stdlib + shared `_compose` contracts), and never write into `Brain Harness`.
- Security note: `dock.yaml` `boundaries.paths`/`operations` are an **advisory denylist only** (evadable via alternate flags or scripting — not a hard security sandbox), and `compb:<sha256>` composition receipts are **unkeyed SHA-256 checksums** (tamper-evident against accidental edits, not keyed cryptographic signatures).
- Operational honesty notes:
  - `connections.json` leaves 2/34 bindings existence-only (`expected_sha256: null`): `cards/snap_memory.json` (mutable episodic log) and `catalog.json` (regenerated index). Directory binding `harness-mind-artifact-miner/fixtures/conversations_sample` is tree-hash verified via `_dir_tree_sha256`.
  - `harness-reverse-engineering` `yara` scanning runs the unavailable-only branch unless `yara-python` is installed; `ontology-spider` interop tests are manual-only outside `requirements-ci.lock`.
  - Portal-Hub `connections-map` and `adapt` emit **terminal artifacts** (no downstream recipe consumer until pick `#34` lands).
- Never run bare `pytest` from the repo root (28 `harness-*/tests/` directories share basenames like `test_skills_smoke.py` and cause `import file mismatch` collection errors); run `pytest tests/` for `_compose` or scope to one `harness-<name>/tests/` directory, and run `ruff check _compose/ tests/` for lint.

Deep references: [Architecture](_compose/ARCHITECTURE.md), [CLI Reference](_compose/CLI_REFERENCE.md), [Catalog](catalog.json), [Recipes](recipes/).
