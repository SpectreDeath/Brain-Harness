# Operations Runbook: `harness-osint`

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [Provenance](PROVENANCE.md)

## Lifecycle & Inspection

```powershell
harness dock inspect .
harness dock list
```

## Verification & Reference Case Showcase

All commands below run either from `Brain Harness` or directly inside this harness directory (invoke Prime `.venv\Scripts\harness.exe` if `harness` is not on global `PATH`):

```powershell
harness dock run harness-osint validate
harness dock run harness-osint audit-docs
harness dock run harness-osint icm-audit
harness dock run harness-osint icm-links
harness dock run harness-osint test
harness dock run harness-osint triage-fixtures
harness icm audit .
harness icm links .
harness icm quotes .
harness spawn check-drift .
```

To connect external case directories in place (never importing into the repository), audit all connected sources, or launch the Multi-Source OSINT Case Manager dashboard (`127.0.0.1:8767`):

```powershell
python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py source-add D:\Investigations\Active --label "Active Cases"
python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py source-add E:\Archives\Reference --mode read_only --label "Read-Only Reference"
python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-reason "Correlate shared IOCs across Active Cases and Read-Only Reference"
python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-audit --rebuild-index
python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py case-dashboard --port 8767 --open-browser
```

To regenerate interactive artifacts (HTML brief, KG triples, GeoJSON, Isnad claims, and card Markdown) from the synthetic reference case into a temporary output directory:

```powershell
python .agents/skills/agent-reach-browser-bridge/scripts/osint_triage.py run-case fixtures/case_manifest.json --output-dir .scratch/demo_case
```

## Re-Materializing From Prime

When upstream skills or docs change on `Brain Harness`, run `harness spawn review` first to verify the canonical SHA-256 digest before running `harness spawn run --materialize ... --approve-dock`.

## Merge-Back & Adoption

1. Stage candidate insights only with empirical evidence:
   `harness spawn propose <SPAWN_ID> --task-id <TASK> --cue "..." --lesson "..." --evidence "..."`
2. Review and explicitly approve or reject from Prime:
   `harness spawn adopt <PROPOSAL_ID>` or `harness spawn reject <PROPOSAL_ID>`

> **Guardrail:** Never silently auto-adopt child learnings and never raw `git merge` a trimmed domain harness branch into `Brain Harness` `main`.
