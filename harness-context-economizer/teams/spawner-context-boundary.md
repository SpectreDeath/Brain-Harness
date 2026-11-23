---
title: Spawner vs Prime Context Budget Contract
status: verified
description: Domain harness AGENTS.md < 60 lines vs Prime AGENTS.md and trimmed 5-skill catalog savings.
consumes: ../_shared/voice.md
produces: ../CONTEXT.md
---

# Spawner vs Prime Context Budget Contract

## Scope
- Prime `AGENTS.md`: 109 lines (`harness context lint` status: clean)
- Prime skills catalog: 114 skills (~8392 est. tokens)
- Spawned domain harness: 5 skills (~371 est. tokens, 95.58% reduction)

## Inputs
- Shared conventions: `../_shared/voice.md`

## Check
Run `harness icm index teams --root .`, `harness icm audit .`, and `harness icm links .`.
