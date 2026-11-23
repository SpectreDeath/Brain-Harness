# harness-literature-media-forge — ICM Operational Contract

Form: `knowledge_bundle` | Domain: `knowledge_distillation`

## Navigation
- Concepts index: [concepts/_index.md](concepts/_index.md)
- Concept template: [_templates/concept-template.md](_templates/concept-template.md)
- Factory voice: [_shared/voice.md](_shared/voice.md)
- Overview & scope: [README.md](README.md)

## Inputs
- Raw source excerpts: `sources/raw/`
- Keep-out rules: `_meta/keep-out.txt`

## Do NOT load
- Do NOT load unbundled Prime skills outside `.agents/skills/`
- Do NOT load raw archives outside the active step contract

## Outputs
- Verbatim-grounded concepts in `concepts/` and rebuilt `concepts/_index.md`

## Check
Run `harness icm quotes .`, `harness icm audit .`, and `harness icm links .`.
