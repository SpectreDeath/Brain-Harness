# harness-electronics-lab — ICM Operational Contract

Form: `system_map` | Domain: `electronics_engineering`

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
- Do NOT fabricate SPICE waveforms, component ratings, or vendor pricing without fixture/tool output

## Outputs
- Updated noun/verb indexes in `objects/_index.md` and `processes/_index.md`

## Check
Run `python _tools/audit_docs.py` and `python -m pytest -vv tests` after seam mapping updates.
