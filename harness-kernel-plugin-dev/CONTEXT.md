# harness-kernel-plugin-dev — ICM Operational Contract

Form: `system_map` | Domain: `software_engineering`

## Navigation
- System objects: [objects/_index.md](objects/_index.md)
- System processes: [processes/_index.md](processes/_index.md)
- Object template: [_templates/object-template.md](_templates/object-template.md)
- Factory voice: [_shared/voice.md](_shared/voice.md)
- Overview & scope: [README.md](README.md)

## Inputs
- Architecture baseline: `_shared/voice.md`
- Mapped entities under `objects/` and `processes/`

## Do NOT load
- Do NOT load unbundled Prime skills outside `.agents/skills/`
- Do NOT load raw archives outside the active step contract

## Outputs
- Updated noun/verb indexes in `objects/_index.md` and `processes/_index.md`

## Check
Run `harness icm audit .` and `harness icm links .` after seam mapping updates.
