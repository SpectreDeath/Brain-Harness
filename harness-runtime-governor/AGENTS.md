# harness-runtime-governor

Agent Loop Layering, 4-Tier Permission Sandboxes & Bifurcated Context Governor Harness (`domain=agent_orchestration`, ICM form: `context_map`).

## Routing Table
- Overview & Quick Start: [README.md](README.md)
- Operational Contracts: [CONTEXT.md](CONTEXT.md)
- Worked Use Cases: [docs/USE_CASES.md](docs/USE_CASES.md)
- Graph & KI Provenance: [docs/PROVENANCE.md](docs/PROVENANCE.md)
- Operations Runbook: [docs/RUNBOOK.md](docs/RUNBOOK.md)
- Factory Voice: [_shared/voice.md](_shared/voice.md)

## Included Skills (6)
- `icm-workspace-architect`: [.agents/skills/icm-workspace-architect/SKILL.md](.agents/skills/icm-workspace-architect/SKILL.md)
- `pi-coding-harness`: [.agents/skills/pi-coding-harness/SKILL.md](.agents/skills/pi-coding-harness/SKILL.md)
- `shim-harness-governor`: [.agents/skills/shim-harness-governor/SKILL.md](.agents/skills/shim-harness-governor/SKILL.md)
- `elephant-goldfish-governor`: [.agents/skills/elephant-goldfish-governor/SKILL.md](.agents/skills/elephant-goldfish-governor/SKILL.md)
- `context-engineering-architect`: [.agents/skills/context-engineering-architect/SKILL.md](.agents/skills/context-engineering-architect/SKILL.md)
- `crafting-skills`: [.agents/skills/crafting-skills/SKILL.md](.agents/skills/crafting-skills/SKILL.md)

## Domain Rules
- Read `CONTEXT.md` before running any stage; stay within `<8,000` tokens per step.
- Stage learnings via `harness spawn propose`; never auto-adopt or raw-merge into Prime.
