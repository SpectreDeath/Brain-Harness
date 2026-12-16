# Operations Runbook: `harness-data-viz`

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [Provenance](PROVENANCE.md)

## Verification

Run directly inside `harness-data-viz/`:

```powershell
python _tools/audit_docs.py
python -m pytest -q tests
python .agents/skills/exploratory-data-viz/scripts/viz_cli.py run-pipeline fixtures/default_manifest.json --detail summary
```

## Merge-Back & Adoption

1. Stage empirical insights only via `harness spawn propose`.
2. Never silently auto-adopt child learnings into `Brain Harness` `main`.
