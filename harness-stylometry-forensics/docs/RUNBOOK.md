# Operations Runbook: `harness-stylometry-forensics`

Links: [README](../README.md) | [Operational Contract](../CONTEXT.md) | [Provenance](PROVENANCE.md)

## Verification

Run from inside `harness-stylometry-forensics`:

```powershell
python _tools/audit_docs.py
python -m pytest -q tests
python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py run-pipeline fixtures/stylo_manifest.json --detail summary
```

## Guardrails

- Pure Python stdlib only inside `_tools/stylo_core` (zero `nltk`, `spacy`, `numpy`, or `harness.*` imports).
- Never emit CWD log files on import or execute network downloads.
- Rebuild `records/_index.md` via `.agents/skills/icm-workspace-architect/scripts/icm_index.py` whenever adding record cards.
