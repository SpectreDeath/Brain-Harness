# Operations Runbook: `harness-literature-media-forge`

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [Provenance](PROVENANCE.md)

## Lifecycle & Inspection

```powershell
harness dock inspect .
harness dock list
```

## Verification

All commands below run either from `Brain Harness` or directly inside this harness directory (invoke Prime `.venv\Scripts\harness.exe` if `harness` is not on global `PATH`):

```powershell
harness dock run harness-literature-media-forge validate
harness dock run harness-literature-media-forge audit-docs
harness dock run harness-literature-media-forge icm-audit
harness dock run harness-literature-media-forge icm-links
harness icm audit .
harness icm links .
harness icm quotes .
harness spawn check-drift .
```

## Re-Materializing From Prime

When upstream skills or docs change on `Brain Harness`, run `harness spawn review` first to verify the canonical SHA-256 digest before running `harness spawn run --materialize ... --approve-dock`.

## Merge-Back & Adoption

1. Stage candidate insights only with empirical evidence:
   `harness spawn propose <SPAWN_ID> --task-id <TASK> --cue "..." --lesson "..." --evidence "..."`
2. Review and explicitly approve or reject from Prime:
   `harness spawn adopt <PROPOSAL_ID>` or `harness spawn reject <PROPOSAL_ID>`

> **Guardrail:** Never silently auto-adopt child learnings and never raw `git merge` a trimmed domain harness branch into `Brain Harness` `main`.
