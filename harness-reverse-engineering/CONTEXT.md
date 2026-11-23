# harness-reverse-engineering — ICM Operational Contract

Form: `pipeline` | Domain: `reverse_engineering`

## Navigation
- Stage 01 Research: [stages/01_research/CONTEXT.md](stages/01_research/CONTEXT.md)
- Stage 02 Draft: [stages/02_draft/CONTEXT.md](stages/02_draft/CONTEXT.md)
- Stage 03 Delivery: [stages/03_delivery/CONTEXT.md](stages/03_delivery/CONTEXT.md)
- Factory voice: [_shared/voice.md](_shared/voice.md)
- Overview & scope: [README.md](README.md)

## Inputs
- Shared harness conventions: `_shared/voice.md`
- Stage specs under `stages/`

## Do NOT load
- Do NOT load unbundled Prime skills outside `.agents/skills/`
- Do NOT load raw archives outside the active step contract

## Outputs
- Verified stage outputs under `stages/*/output/` and `check.md` verdicts

## Check
Run `harness icm audit .`, `harness icm links .`, and verify each stage `check.md`.
