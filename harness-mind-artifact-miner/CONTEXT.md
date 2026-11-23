# harness-mind-artifact-miner — ICM Operational Contract

Form: `record_library` | Domain: `memory_and_epistemics`

## Navigation
- Active records index: [records/_index.md](records/_index.md)
- Record template: [_templates/record-template.md](_templates/record-template.md)
- Factory voice: [_shared/voice.md](_shared/voice.md)
- Overview & scope: [README.md](README.md)

## Inputs
- Existing records shelf: `records/_index.md`
- Template schema: `_templates/record-template.md`

## Do NOT load
- Do NOT load unbundled Prime skills outside `.agents/skills/`
- Do NOT load raw archives outside the active step contract

## Outputs
- Uniform frontmatter cards in `records/` with rebuilt `records/_index.md`

## Check
Run `harness icm index records --root .`, `harness icm audit .`, and `harness icm links .`.
