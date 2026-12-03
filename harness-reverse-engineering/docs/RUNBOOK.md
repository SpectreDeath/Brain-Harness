# Operations Runbook: `harness-reverse-engineering`

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [CLI Reference](CLI_REFERENCE.md) | [Architecture](ARCHITECTURE.md) | [Provenance](PROVENANCE.md)

## Lifecycle & Inspection

```powershell
harness dock inspect .
harness dock list
```

## Verification

All commands below run either from `Brain Harness` or directly inside this harness directory (invoke Prime `.venv\Scripts\harness.exe` and `.venv\Scripts\python.exe` if `harness` is not on global `PATH`):

```powershell
harness dock run harness-reverse-engineering validate
harness dock run harness-reverse-engineering audit-docs
harness dock run harness-reverse-engineering icm-audit
harness dock run harness-reverse-engineering icm-links
harness dock run harness-reverse-engineering icm-verdicts
harness icm audit .
harness icm links .
harness icm quotes .
harness spawn check-drift .
```

## Behavioral Test & Pipeline Verification

Run the smoke and golden behavioral suite ([test_engines_golden.py](../tests/test_engines_golden.py)) via Prime's Python runtime:

```powershell
harness dock run harness-reverse-engineering test
python -m pytest -v tests
```

All bundled skill scripts (`rea_toolkit_engine.py`, `re_triage.py`, `binary_forensics.py`, `package_release_audit.py`, `firmware_forensics.py`, `data_debug_forensics.py`, `bundle_model_audit.py`, `deobf_capa_audit.py`, `rol_engine.py`, `facet_engine.py`, `isnad_audit.py`) run offline via `_tools/re_core/` against [fixtures/](../fixtures/reconstructed_add.py) and stage outputs under `stages/*/output/`.

## Re-Materializing & Safe Digest Resync

When upstream skills or docs change on `Brain Harness`, run `harness spawn review` first to verify the canonical SHA-256 digest before running `harness spawn run --materialize ... --approve-dock`. When intentionally improving scripts, stage artifacts, or docs inside this harness, recompute `.harness/spawn_tree_digest.json` via Prime's `materialize` digest helpers and confirm `harness spawn check-drift .` reports `drifted: false`.

## Merge-Back & Adoption

1. Stage candidate insights only with empirical evidence:
   `harness spawn propose <SPAWN_ID> --task-id <TASK> --cue "..." --lesson "..." --evidence "..."`
2. Review and explicitly approve or reject from Prime:
   `harness spawn adopt <PROPOSAL_ID>` or `harness spawn reject <PROPOSAL_ID>`

> **Guardrail:** Never silently auto-adopt child learnings and never raw `git merge` a trimmed domain harness branch into `Brain Harness` `main`.
