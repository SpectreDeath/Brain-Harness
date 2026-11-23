---
consumes: _shared/voice.md
---

# harness-context-economizer — ICM Operational Contract

Form: `context_map` | Domain: `context_engineering`

## Navigation
- Domains index: [teams/_index.md](teams/_index.md)
- Core domain contract: [teams/core-domain.md](teams/core-domain.md)
- Factory voice: [_shared/voice.md](_shared/voice.md)
- Overview & scope: [README.md](README.md)

## Inputs
- Shared boundary rules: `_shared/voice.md`
- Domain contracts in `teams/`

## Do NOT load
- Do NOT load unbundled Prime skills outside `.agents/skills/`
- Do NOT load raw archives outside the active step contract

## Outputs
- Verified cross-domain boundary specs under `teams/`

## Check
Run `harness icm audit .` and `harness icm links .` after boundary edits.
