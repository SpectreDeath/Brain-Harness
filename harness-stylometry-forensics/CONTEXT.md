# harness-stylometry-forensics — ICM Operational Contract

Form: `record_library` | Domain: `linguistic_and_stylometric_forensics`

## Navigation
- Active records index: [records/_index.md](records/_index.md)
- Record template: [_templates/record-template.md](_templates/record-template.md)
- Factory voice: [_shared/voice.md](_shared/voice.md)
- Overview & scope: [README.md](README.md)

## Inputs
- Existing records shelf: `records/_index.md`
- Template schema: `_templates/record-template.md`
- Offline fixture corpus: `fixtures/stylo_manifest.json`

## Do NOT load
- Do NOT load unbundled Prime skills outside `.agents/skills/`
- Do NOT load raw multi-megabyte corpora outside bounded `Budgets` limits

## Outputs
- Uniform frontmatter cards in `records/` with rebuilt `records/_index.md`
- Sealed `stylo_core.envelope/1`, `stylo_core.bundle/2`, and `stylo_core.kg_triples/1`

## Check
Run `python _tools/audit_docs.py`, `python -m pytest -q tests`, and `python .agents/skills/stylometric-authorship-forensics/scripts/stylo_cli.py run-pipeline fixtures/stylo_manifest.json --detail summary`.
